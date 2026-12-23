//! Screen measured single-app configurations before spending GPU time
//! comparing their combinations. Inputs never contain launch commands.
use super::*;
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Sample {
    profile: Profile,
    peak_mib: u64,
    host_mib: u64,
    cpus: usize,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Study {
    cpu_pool: String,
    gpu_limit_mib: Option<u64>,
    host_limit_mib: Option<u64>,
    first: Vec<Sample>,
    #[serde(default)]
    second: Vec<Sample>,
}

fn validate(rows: &[Sample], reference: &Profile) -> Result<Vec<usize>> {
    let mut seen = std::collections::HashSet::new();
    rows.iter()
        .map(|s| {
            let p = &s.profile;
            p.total()?;
            ensure!(
                (256..=20480).contains(&s.peak_mib)
                    && (1..=1 << 24).contains(&s.host_mib)
                    && (1..=32).contains(&s.cpus),
                "Invalid peak, host memory or CPU count."
            );
            ensure!(
                seen.insert(&p.name)
                    && p.trials.len() == reference.trials.len()
                    && p.trials
                        .iter()
                        .zip(&reference.trials)
                        .all(|(a, b)| a.case == b.case),
                "Expected unique profile names and matching ordered cases."
            );
            Ok(p.trials
                .iter()
                .zip(&rows[0].profile.trials)
                .filter(|(a, b)| !a.output_sha256.eq_ignore_ascii_case(&b.output_sha256))
                .count())
        })
        .collect()
}

fn solve(
    study: &Study,
    order: &[u32],
    gpu: u64,
    ram: u64,
    policy: &mut policy::Policy,
) -> Result<V> {
    let a = &study.first;
    let b = &study.second;
    ensure!(
        (1..=16).contains(&a.len()) && b.len() <= 16,
        "Provide 1–16 profiles per app."
    );
    let ea = validate(a, &a[0].profile)?;
    let eb = validate(b, &a[0].profile)?;
    let gpu = gpu.min(study.gpu_limit_mib.unwrap_or(gpu));
    let ram = ram.min(study.host_limit_mib.unwrap_or(ram));
    let mut cmd = format!("balance {gpu} {ram} {}", order.len());
    let mut rows = Vec::new();
    for (i, x) in a.iter().enumerate() {
        for j in 0..b.len().max(1) {
            let y = b.get(j);
            let peak = x.peak_mib + y.map_or(0, |s| s.peak_mib);
            let host = x.host_mib + y.map_or(0, |s| s.host_mib);
            let cores = x.cpus + y.map_or(0, |s| s.cpus);
            let changed = ea[i] + eb.get(j).copied().unwrap_or(0);
            let (mut total, mut hidden) = (0, 0);
            for (idx, t) in x.profile.trials.iter().enumerate() {
                let other = y.map_or(0, |s| s.profile.trials[idx].elapsed_us);
                total += t.elapsed_us + other;
                hidden += t.elapsed_us.min(other);
            }
            let id = rows.len();
            cmd.push_str(&format!(
                " {id},{peak},{host},{cores},{total},{hidden},{changed}"
            ));
            rows.push((i, j, peak, host, cores, total, hidden, changed));
        }
    }
    let vote = policy.call(&cmd)?;
    let (id, cost) = vote
        .split_once(' ')
        .context("No output-matched combination fits the current limits.")?;
    let &(i, j, peak, host, cores, total, hidden, changed) = rows
        .get(id.parse::<usize>()?)
        .context("Invalid profile index.")?;
    ensure!(
        peak <= gpu
            && host <= ram
            && cores <= order.len()
            && changed == 0
            && cost.parse::<u64>()? == total - hidden,
        "Invalid balance selection."
    );
    let mut selected = Vec::new();
    let mut offset = 0;
    for s in std::iter::once(&a[i]).chain(b.get(j)) {
        let cpus = planning::csv(&order[offset..offset + s.cpus]);
        offset += s.cpus;
        selected.push(
            json!({"profile":s.profile.name, "working_set_mib":s.peak_mib,
            "host_mib":s.host_mib, "cpu_ids":cpus}),
        );
    }
    Ok(
        json!({"preview":true, "selected":selected, "cases":a[0].profile.trials.len(),
        "considered":rows.len(), "different_outputs":rows.iter().filter(|r|r.7!=0).count(),
        "gpu_limit_mib":gpu, "host_limit_mib":ram, "gpu_slack_mib":gpu-peak, "host_slack_mib":ram-host,
        "serial_us":total,"ideal_overlap_us":total-hidden}),
    )
}

pub(super) fn run(path: &str) -> Result<V> {
    let study: Study = read_json_as(path.as_ref())?;
    let order = planning::cpu_order(&study.cpu_pool)?;
    let hw = host::device()?;
    ensure!(
        hw["cards"].as_array().is_some_and(|c| c.len() == 1),
        "Balance needs one GPU."
    );
    let total = hw["total"].as_u64().context("Missing total memory.")?;
    let free = hw["free"].as_u64().context("Missing free memory.")?;
    let gpu = total.saturating_sub(1024).min(free.saturating_sub(512));
    let ram = hw["ram"].as_u64().context("Missing RAM.")?;
    #[cfg(windows)]
    let ram = ram.min(hw["commit"].as_u64().context("Missing Windows commit.")?);
    solve(
        &study,
        &order,
        gpu,
        ram.saturating_sub(2048),
        &mut policy::Policy::new()?,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample(name: &str, peak: u64, workers: usize, times: [u64; 3]) -> V {
        let trials = times
            .into_iter()
            .enumerate()
            .map(|(i, t)| {
                json!({
                    "case":format!("case{i}"),"elapsed_us":t,"output_sha256":"c".repeat(64)
                })
            })
            .collect::<Vec<_>>();
        json!({"profile":{"name":name,"trials":trials},"cpus":workers,"host_mib":2000,"peak_mib":peak})
    }
    #[test]
    fn minimize_paired_finish_subject_to_resources_and_digests() -> Result<()> {
        let exe = Path::new(env!("CARGO_MANIFEST_DIR")).join("../.lake/build/bin/vramshift-policy");
        if !exe.is_file() && env::var_os("VRAMSHIFT_TEST_LEAN").is_none() {
            return Ok(());
        }
        let mut p = policy::Policy::at(exe)?;
        let mut input = json!({"cpu_pool":"0,1,2,3","first":[
            sample("gpu",4000,1,[5,5,5]),sample("host",2000,3,[16,5,18])],
            "second":[sample("even",3000,2,[17,14,17]),sample("big",4000,1,[15,9,11])]});
        let test = |v: &V, g, r, p: &mut policy::Policy| {
            solve(&serde_json::from_value(v.clone())?, &[0, 2, 1, 3], g, r, p)
        };
        let fit = test(&input, 6000, 4000, &mut p)?;
        assert_eq!(fit["ideal_overlap_us"], 43);
        assert_eq!(fit["selected"][0]["cpu_ids"], "0,2,1");
        assert_eq!(fit["selected"][1]["cpu_ids"], "3");
        assert!(test(&input, 5999, 4000, &mut p).is_err());
        assert!(test(&input, 8000, 3999, &mut p).is_err());
        assert_eq!(test(&input, 8000, 4000, &mut p)?["ideal_overlap_us"], 35);
        input["second"][1]["profile"]["trials"][1]["output_sha256"] = json!("a".repeat(64));
        assert!(test(&input, 6000, 4000, &mut p).is_err());
        assert_eq!(test(&input, 8000, 4000, &mut p)?["different_outputs"], 2);
        input["second"] = json!([]);
        input["gpu_limit_mib"] = json!(2500);
        assert_eq!(test(&input, 8000, 4000, &mut p)?["ideal_overlap_us"], 39);
        input["first"][1]["profile"]["trials"][1]["case"] = json!("different");
        assert!(test(&input, 8000, 4000, &mut p).is_err());
        Ok(())
    }
}
