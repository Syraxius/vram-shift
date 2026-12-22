use super::*;
use std::collections::HashSet;
pub const OS: &str = if cfg!(windows) { "Windows" } else { "Linux" };

#[cfg(windows)]
pub fn started(pid: u32) -> Option<u64> {
    use windows_sys::Win32::{Foundation::*, System::Threading::*};
    unsafe {
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if h.is_null() {
            return None;
        }
        let mut times = [FILETIME::default(); 4];
        let t = times.as_mut_ptr();
        let mut code = 0;
        let ok = GetExitCodeProcess(h, &mut code) != 0
            && code == 259
            && GetProcessTimes(h, t, t.add(1), t.add(2), t.add(3)) != 0;
        CloseHandle(h);
        ok.then_some(((times[0].dwHighDateTime as u64) << 32) | times[0].dwLowDateTime as u64)
    }
}
#[cfg(unix)]
pub fn started(pid: u32) -> Option<u64> {
    let s = fs::read_to_string(format!("/proc/{pid}/stat")).ok()?;
    let (_, s) = s.rsplit_once(')')?;
    if s.trim_start().starts_with('Z') {
        return None;
    }
    s.split_whitespace().nth(19)?.parse().ok()
}
#[cfg(windows)]
fn sockets() -> Result<Vec<(u16, u32, u32)>> {
    use windows_sys::Win32::NetworkManagement::IpHelper::*;
    let mut size = 4096;
    for _ in 0..5 {
        let mut words = vec![0u32; (size as usize).div_ceil(4)];
        let rc = unsafe {
            GetExtendedTcpTable(
                words.as_mut_ptr().cast(),
                &mut size,
                0,
                2,
                TCP_TABLE_OWNER_PID_LISTENER,
                0,
            )
        };
        if rc == 122 {
            continue;
        }
        ensure!(rc == 0, "Unable to read TCP listeners");
        let count = words[0] as usize;
        ensure!(
            4 + count * size_of::<MIB_TCPROW_OWNER_PID>() <= words.len() * 4,
            "Invalid TCP table"
        );
        let rows = unsafe {
            std::slice::from_raw_parts(words[1..].as_ptr().cast::<MIB_TCPROW_OWNER_PID>(), count)
        };
        return Ok(rows
            .iter()
            .map(|r| {
                (
                    u16::from_be(r.dwLocalPort as u16),
                    r.dwOwningPid,
                    r.dwLocalAddr,
                )
            })
            .collect());
    }
    bail!("Listener table changed.")
}
#[cfg(unix)]
fn sockets() -> Result<Vec<(u16, u64, u32)>> {
    let mut out = vec![];
    for line in fs::read_to_string("/proc/net/tcp")?.lines().skip(1) {
        let f = line.split_whitespace().collect::<Vec<_>>();
        if f.len() > 9 && f[3] == "0A" {
            let (addr, p) = f[1].split_once(':').context("Invalid TCP address")?;
            out.push((
                u16::from_str_radix(p, 16)?,
                f[9].parse()?,
                u32::from_str_radix(addr, 16)?,
            ))
        }
    }
    Ok(out)
}
pub fn listeners() -> Result<HashSet<u16>> {
    Ok(sockets()?.iter().map(|s| s.0).collect())
}
pub fn owns(pid: u32, p: u16, addr: std::net::Ipv4Addr) -> Result<bool> {
    for (port, owner, ip) in sockets()? {
        if port != p || !(ip == u32::from_ne_bytes(addr.octets()) || (cfg!(windows) && ip == 0)) {
            continue;
        }
        #[cfg(windows)]
        if owner == pid {
            return Ok(true);
        }
        #[cfg(unix)]
        {
            let want = PathBuf::from(format!("socket:[{owner}]"));
            for f in fs::read_dir(format!("/proc/{pid}/fd"))?.flatten() {
                if fs::read_link(f.path()).ok().as_ref() == Some(&want) {
                    return Ok(true);
                }
            }
        }
    }
    Ok(false)
}
pub fn lab() -> V {
    let read = || -> Result<V> {
        let dir = data()?.join("lab");
        let file = dir.join("progress.json");
        ensure!(file.metadata()?.len() <= 16384, "Bad progress");
        let mut v = read_json(&file)?;
        let id = v["run"]
            .as_str()
            .filter(|s| s.len() == 32 && s.bytes().all(|b| b.is_ascii_hexdigit()))
            .context("Invalid run")?
            .to_string();
        if active(&v) {
            let pid = u32::try_from(v["pid"].as_u64().context("Invalid PID")?)?;
            let alive = started(pid).is_some_and(|start| {
                #[cfg(windows)]
                {
                    start as f64 / 1e7 - 11644473600.0
                        <= v["updated"].as_f64().unwrap_or(f64::MAX) + 1.
                }
                #[cfg(unix)]
                {
                    let _ = start;
                    true
                }
            });
            if !alive {
                v["state"] = json!("Interrupted");
            }
        }
        v["stopping"] = json!(dir.join(format!("{id}.stop")).exists());
        Ok(v)
    };
    read().unwrap_or_default()
}
pub fn active(v: &V) -> bool {
    matches!(v["state"].as_str(), Some("Running" | "Waiting for GPU"))
}
pub fn ensure_idle_lab() -> Result<()> {
    ensure!(
        !active(&lab()),
        "A GPU benchmark is running. Wait for it to finish before using the GPU."
    );
    Ok(())
}
pub fn stop_trial(q: &V) -> Result<V> {
    let state = lab();
    ensure!(
        active(&state) && state["run"] == q["run"],
        "This test has ended or changed."
    );
    let run = state["run"].as_str().context("Missing run")?;
    fs::File::create_new(data()?.join("lab").join(format!("{run}.stop")))?;
    Ok(json!(true))
}

pub fn hardware() -> Result<V> {
    let mut p = silent(Command::new("nvidia-smi").args([
        "--query-gpu=uuid,name,driver_version,memory.total,memory.free,utilization.gpu",
        "--format=csv,noheader,nounits",
    ]))
    .stdout(Stdio::piped())
    .stderr(Stdio::null())
    .spawn()?;
    let until = Instant::now() + Duration::from_secs(8);
    while p.try_wait()?.is_none() {
        if Instant::now() > until {
            let _ = p.kill();
            let _ = p.wait();
            bail!("GPU query timed out.")
        }
        std::thread::sleep(Duration::from_millis(10))
    }
    let out = p.wait_with_output()?;
    ensure!(out.status.success(), "GPU query failed");
    let s = std::str::from_utf8(&out.stdout)?.trim();
    parse_inventory(s)
}

pub(crate) fn parse_inventory(s: &str) -> Result<V> {
    let mut cards = Vec::new();
    let mut known = HashSet::new();
    for row in s.lines() {
        let f = row.split(',').map(str::trim).collect::<Vec<_>>();
        ensure!(
            f.len() == 6 && cards.len() < 64,
            "Expected 1–64 NVIDIA GPUs with UUIDs."
        );
        let id = groups::uuid(f[0])?;
        ensure!(known.insert(id.clone()), "Duplicate GPU UUID.");
        let (total, free) = (f[3].parse::<u32>()?, f[4].parse::<u32>()?);
        ensure!(free <= total && total > 0, "Invalid GPU memory");
        cards.push(json!({"uuid":id,"device":f[1],"driver":f[2],"total":total,"free":free,"usage":f[5].parse::<u32>()?}));
    }
    ensure!(!cards.is_empty(), "No NVIDIA GPU found.");
    // Legacy fields describe a single physical card, never pooled VRAM.
    let mut v = cards[0].clone();
    v["cards"] = json!(cards);
    Ok(v)
}
#[cfg(unix)]
pub fn ram() -> Result<u64> {
    Ok(fs::read_to_string("/proc/meminfo")?
        .lines()
        .find(|s| s.starts_with("MemAvailable:"))
        .and_then(|s| s.split_whitespace().nth(1))
        .context("No RAM reading")?
        .parse::<u64>()?
        / 1024)
}
pub fn device() -> Result<V> {
    let mut v = hardware()?;
    #[cfg(unix)]
    {
        v["ram"] = json!(ram()?);
    }
    #[cfg(windows)]
    {
        use windows_sys::Win32::System::ProcessStatus::*;
        let mut info = PERFORMANCE_INFORMATION::default();
        ensure!(
            unsafe { GetPerformanceInfo(&mut info, size_of_val(&info) as u32) } != 0,
            "No host counters"
        );
        v["ram"] = json!((info.PhysicalAvailable * info.PageSize) >> 20);
        v["physical"] = json!((info.PhysicalTotal * info.PageSize) >> 20);
        v["commit"] =
            json!((info.CommitLimit.saturating_sub(info.CommitTotal) * info.PageSize) >> 20);
    }
    Ok(v)
}
pub fn export(state: &V) -> Result<V> {
    let dir = data()?.join("diagnostics");
    fs::create_dir_all(&dir)?;
    let path = dir.join(format!("report-{}.json", uid()));
    let mut counters = json!({});
    for k in ["epoch", "retries", "restored", "restarts", "max_wait_ms"] {
        if state["telemetry"][k].is_u64() {
            counters[k] = state["telemetry"][k].clone()
        }
    }
    let mut cap = device().unwrap_or_default();
    let check = diagnostics::recent(&cap);
    if let Some(m) = cap.as_object_mut() {
        m.retain(|_, v| v.is_u64());
    }
    private_file(
        &path,
        &json!({"schema":1,"os":OS,"capacity_mib":cap,"session":counters,"gpu_check":check}),
    )?;
    Ok(json!(path))
}
