//! Preview an idle device budget and spread an explicit CPU allowance over L2 groups.
//! The preview doesn't reserve hardware or rewrite a command line.
use super::*;

pub const CPUS: &str = "VRAMSHIFT_CPUS";

pub fn parse(spec: &str) -> Result<u64> {
    let mut mask = 0;
    for field in spec.split(',') {
        ensure!(
            !field.is_empty() && field.bytes().all(|c| c.is_ascii_digit()),
            "Expected a comma-separated list of logical CPUs."
        );
        let bit = 1u64
            .checked_shl(field.parse()?)
            .context("Expected CPU IDs 0–63.")?;
        ensure!(mask & bit == 0, "Duplicate logical CPU.");
        mask |= bit;
    }
    Ok(mask)
}

#[cfg(unix)]
fn allowed() -> Result<u64> {
    let mut set = unsafe { std::mem::zeroed::<libc::cpu_set_t>() };
    ensure!(
        unsafe { libc::sched_getaffinity(0, size_of_val(&set), &mut set) } == 0,
        "Cannot read CPU affinity."
    );
    Ok((0..64)
        .filter(|&i| unsafe { libc::CPU_ISSET(i, &set) })
        .fold(0, |bits, i| bits | (1 << i)))
}

#[cfg(windows)]
fn allowed() -> Result<u64> {
    use windows_sys::Win32::System::Threading::*;
    let (mut proc, mut system) = (0, 0);
    ensure!(
        unsafe { GetActiveProcessorGroupCount() } == 1
            && unsafe { GetProcessAffinityMask(GetCurrentProcess(), &mut proc, &mut system) } != 0,
        "Expected a single Windows processor group and readable CPU affinity."
    );
    Ok(proc as u64)
}

pub fn affinity(a: &catalog::App) -> Result<Option<u64>> {
    let Some(value) = catalog::env_vars(a, false)?.remove(CPUS) else {
        return Ok(None);
    };
    let mask = parse(&value)?;
    ensure!(
        mask & !allowed()? == 0,
        "Requested CPUs exceed the launcher's allowance."
    );
    Ok(Some(mask))
}

#[cfg(unix)]
fn caches(mask: u64) -> Result<Vec<u64>> {
    let mut groups = std::collections::BTreeSet::new();
    for i in 0..64 {
        if mask & (1 << i) == 0 {
            continue;
        }
        let path = format!("/sys/devices/system/cpu/cpu{i}/cache");
        for dir in fs::read_dir(path)? {
            let dir = dir?.path();
            if !dir
                .file_name()
                .unwrap()
                .as_encoded_bytes()
                .starts_with(b"index")
            {
                continue;
            }
            let read = |key| fs::read_to_string(dir.join(key));
            if read("level")?.trim() == "2" && matches!(read("type")?.trim(), "Data" | "Unified") {
                let mut bits = 0;
                for word in read("shared_cpu_map")?
                    .trim()
                    .rsplit(',')
                    .take(2)
                    .enumerate()
                {
                    bits |= u64::from(u32::from_str_radix(word.1, 16)?) << (32 * word.0);
                }
                ensure!(bits & (1 << i) != 0, "Inconsistent CPU topology.");
                groups.insert(bits);
            }
        }
    }
    Ok(groups.into_iter().collect())
}

#[cfg(windows)]
fn caches(_: u64) -> Result<Vec<u64>> {
    use windows_sys::Win32::System::SystemInformation::*;
    // Query variable-length x64 CACHE_RELATIONSHIP records into aligned memory.
    let mut size = 0;
    unsafe { GetLogicalProcessorInformationEx(RelationCache, std::ptr::null_mut(), &mut size) };
    ensure!((56..=1 << 20).contains(&size), "Invalid CPU topology size.");
    let mut buf = vec![0u64; (size as usize).div_ceil(8)];
    ensure!(
        unsafe {
            GetLogicalProcessorInformationEx(RelationCache, buf.as_mut_ptr().cast(), &mut size)
        } != 0,
        "Cannot read cache topology."
    );
    let mut records =
        unsafe { std::slice::from_raw_parts(buf.as_ptr().cast::<u8>(), size as usize) };
    let mut groups = Vec::new();
    while !records.is_empty() {
        ensure!(records.len() >= 56, "Short cache header.");
        let len = u32::from_le_bytes(records[4..8].try_into()?) as usize;
        ensure!(
            (56..=records.len()).contains(&len)
                && u32::from_le_bytes(records[..4].try_into()?) == RelationCache as u32
                && u16::from_le_bytes(records[38..40].try_into()?) <= 1
                && records[48..50] == [0, 0],
            "Invalid cache record."
        );
        if records[8] == 2 && matches!(u32::from_le_bytes(records[16..20].try_into()?), 0 | 2) {
            groups.push(u64::from_le_bytes(records[40..48].try_into()?));
        }
        records = &records[len..];
    }
    Ok(groups)
}

fn order(mask: u64, groups: Vec<u64>) -> Result<Vec<u32>> {
    let mut covered = 0;
    let mut items = Vec::new();
    for group in groups {
        let group = group & mask;
        ensure!(group & covered == 0, "Overlapping L2 groups.");
        covered |= group;
        items.extend((0..64u32).filter(|i| group & (1 << i) != 0).enumerate());
    }
    ensure!(covered == mask, "L2 topology is incomplete.");
    items.sort_unstable();
    Ok(items.into_iter().map(|(_, cpu)| cpu).collect())
}

pub fn csv(ids: &[u32]) -> String {
    ids.iter().map(u32::to_string).collect::<Vec<_>>().join(",")
}

pub fn cpu_order(pool: &str) -> Result<Vec<u32>> {
    let mask = parse(pool)?;
    ensure!(
        mask & !allowed()? == 0,
        "CPU pool exceeds the launcher's allowance."
    );
    order(mask, caches(mask)?)
}

pub fn cpus(count: usize, pool: &str) -> Result<V> {
    let mask = parse(pool)?;
    ensure!(
        mask & !allowed()? == 0 && (1..=32).contains(&count) && count <= mask.count_ones() as usize,
        "Choose 1–32 CPUs within the permitted list."
    );
    let groups = caches(mask)?;
    let available = groups.iter().filter(|&&g| g & mask != 0).count();
    let order = order(mask, groups)?;
    let result = policy::Policy::new()?.call(&format!("cpu-select {count} {}", csv(&order)))?;
    ensure!(result == csv(&order[..count]), "Invalid CPU selection.");
    Ok(
        json!({"variable":format!("{CPUS}={result}"),"l2_groups_used":available.min(count),
        "remaining":csv(&order[count..])}),
    )
}

pub fn capacity(count: u64, unit: u64, fixed: u64, peer: u64) -> Result<V> {
    ensure!(
        (1..=1000000).contains(&count)
            && (1..=1048576).contains(&unit)
            && (256..=20480).contains(&fixed)
            && (peer == 0 || (256..=20480).contains(&peer)),
        "Use positive units in MiB, a fixed peak of 256–20480 MiB and a peer peak or zero."
    );
    let hw = host::hardware()?;
    ensure!(
        hw["cards"].as_array().is_some_and(|c| c.len() == 1),
        "This preview requires one GPU."
    );
    let total = hw["total"].as_u64().context("Missing total memory")?;
    let free = hw["free"].as_u64().context("Missing free memory")?;
    ensure!(free <= total, "Invalid free memory.");
    let out = policy::Policy::new()?.call(&format!(
        "capacity {total} {free} {peer} {fixed} {unit} {count}"
    ))?;
    let (cap, n) = out.split_once(' ').context("Invalid capacity response.")?;
    let (cap, n) = (cap.parse::<u64>()?, n.parse::<u64>()?);
    ensure!(
        cap >= fixed && n <= count && fixed + n * unit <= cap,
        "Insufficient space for the fixed peak and peer."
    );
    Ok(
        json!({"free_mib":free,"total_mib":total,"peer_mib":peer,"capacity_mib":cap,
        "fixed_mib":fixed,"unit_mib":unit,"resident":n,"host":count-n,
        "planned_mib":fixed+n*unit,"slack_mib":cap-fixed-n*unit}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_allowed_cpus() {
        for invalid in ["", "0,0", "2,02", "0, 1", "64", "-1", "2-3", "1,"] {
            assert!(parse(invalid).is_err());
        }
        assert_eq!(parse("0,63").unwrap(), 1 | (1 << 63));
        assert!(order(7, vec![3, 6]).is_err());
        assert!(order(7, vec![3]).is_err());
        assert_eq!(
            order(0xff, vec![0xf0, 15]).unwrap(),
            [0, 4, 1, 5, 2, 6, 3, 7]
        );
        assert_eq!(order(0x37, vec![0xf0, 15]).unwrap(), [0, 4, 1, 5, 2]);
    }
}
