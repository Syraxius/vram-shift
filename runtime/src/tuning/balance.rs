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
    apps: Vec<Vec<Sample>>,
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
    ensure!((1..=32).contains(&study.apps.len()), "Supply 1–32 apps.");
    let mut count = 1;
    for profiles in &study.apps {
        ensure!(
            (1..=16).contains(&profiles.len()),
            "Supply 1–16 profiles per app."
        );
        count *= profiles.len();
        ensure!(
            count <= 256,
            "At most 256 combinations. Shortlist profiles first."
        );
    }
    let reference = &study.apps[0][0].profile;
    let changes = study
        .apps
        .iter()
        .map(|rows| validate(rows, reference))
        .collect::<Result<Vec<_>>>()?;
    let gpu = gpu.min(study.gpu_limit_mib.unwrap_or(gpu));
    let ram = ram.min(study.host_limit_mib.unwrap_or(ram));
    struct Row<'a> {
        samples: Vec<&'a Sample>,
        peak: u64,
        host: u64,
        cores: usize,
        total: u64,
        ideal: u64,
        changed: usize,
    }
    let mut rows = Vec::with_capacity(count);
    // Mixed-radix enumeration, preserving the user's order on exact ties.
    // Limits above bound even 32 * 1024 one-day timings well below u64::MAX.
    for mut idx in 0..count {
        let mut stride = count;
        let mut row = Row {
            samples: Vec::new(),
            peak: 0,
            host: 0,
            cores: 0,
            total: 0,
            ideal: 0,
            changed: 0,
        };
        let mut longest = vec![0; reference.trials.len()];
        for (profiles, mismatches) in study.apps.iter().zip(&changes) {
            stride /= profiles.len();
            let choice = idx / stride;
            idx %= stride;
            let sample = &profiles[choice];
            row.changed += mismatches[choice];
            row.peak += sample.peak_mib;
            row.host += sample.host_mib;
            row.cores += sample.cpus;
            row.samples.push(sample);
            for (duration, trial) in longest.iter_mut().zip(&sample.profile.trials) {
                *duration = (*duration).max(trial.elapsed_us);
                row.total += trial.elapsed_us;
            }
        }
        row.ideal = longest.iter().sum();
        rows.push(row);
    }
    // Lean returns the first minimum. Prefer less total work for equal
    // optimistic finish times, leaving useful capacity for other apps.
    rows.sort_by_key(|r| r.total);
    let mut cmd = format!("balance {gpu} {ram} {}", order.len());
    for (id, r) in rows.iter().enumerate() {
        cmd.push_str(&format!(
            " {id},{},{},{},{},{},{},{}",
            r.peak,
            r.host,
            r.cores,
            r.total,
            r.total - r.ideal,
            r.changed,
            r.samples.len()
        ));
    }
    let vote = policy.call(&cmd)?;
    let (id, cost) = vote
        .split_once(' ')
        .context("No output-matched combination fits the current limits.")?;
    let row = rows
        .get(id.parse::<usize>()?)
        .context("Invalid profile index.")?;
    ensure!(
        row.peak <= gpu
            && row.host <= ram
            && row.cores <= order.len()
            && row.changed == 0
            && cost.parse::<u64>()? == row.ideal,
        "Invalid balance selection."
    );
    let mut selected = Vec::new();
    let mut offset = 0;
    for s in &row.samples {
        let cpus = planning::csv(&order[offset..offset + s.cpus]);
        offset += s.cpus;
        selected.push(
            json!({"profile":s.profile.name, "working_set_mib":s.peak_mib,
            "host_mib":s.host_mib, "cpu_ids":cpus}),
        );
    }
    Ok(
        json!({"preview":true, "selected":selected, "cases":reference.trials.len(),
        "considered":rows.len(), "different_outputs":rows.iter().filter(|r|r.changed!=0).count(),
        "gpu_limit_mib":gpu, "host_limit_mib":ram, "gpu_slack_mib":gpu-row.peak, "host_slack_mib":ram-row.host,
        "serial_us":row.total,"ideal_overlap_us":row.ideal}),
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
        let mut input = json!({"cpu_pool":"0,1,2,3","apps":[[
            sample("gpu",4000,1,[5,5,5]),sample("host",2000,3,[16,5,18])],
            [sample("even",3000,2,[17,14,17]),sample("big",4000,1,[15,9,11])]]});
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
        input["apps"][1][1]["profile"]["trials"][1]["output_sha256"] = json!("a".repeat(64));
        assert!(test(&input, 6000, 4000, &mut p).is_err());
        assert_eq!(test(&input, 8000, 4000, &mut p)?["different_outputs"], 2);
        input["apps"].as_array_mut().unwrap().pop();
        input["gpu_limit_mib"] = json!(2500);
        assert_eq!(test(&input, 8000, 4000, &mut p)?["ideal_overlap_us"], 39);
        input["apps"][0][1]["profile"]["trials"][1]["case"] = json!("different");
        assert!(test(&input, 8000, 4000, &mut p).is_err());
        let specs = vec![
            sample("large", 4000, 1, [3, 7, 4]),
            sample("small", 1500, 1, [8, 6, 7]),
        ];
        let triple = json!({"cpu_pool":"0,1,2,3","apps":[specs,specs,specs]});
        let best = test(&triple, 9500, 6000, &mut p)?;
        assert_eq!(best["ideal_overlap_us"], 21);
        assert_eq!(best["selected"].as_array().unwrap().len(), 3);
        assert_eq!(best["considered"], 8);
        assert_eq!(best["serial_us"], 63);
        assert!(test(&triple, 4499, 6000, &mut p).is_err());
        let invalid = |a: V, p: &mut policy::Policy| {
            test(&json!({"cpu_pool":"0","apps":a}), 10000, 10000, p).is_err()
        };
        assert!(invalid(json!([]), &mut p));
        assert!(invalid(json!([[]]), &mut p));
        assert!(invalid(json!(vec![&specs; 9]), &mut p));
        let eq = vec![sample("a", 256, 1, [3; 3]), sample("b", 256, 1, [3; 3])];
        let many = json!({"cpu_pool":"0","apps":vec![&eq;8]});
        let decision = solve(
            &serde_json::from_value(many)?,
            &[0, 1, 2, 3, 4, 5, 6, 7],
            2048,
            16000,
            &mut p,
        )?;
        assert_eq!(decision["considered"], 256);
        assert_eq!(decision["ideal_overlap_us"], 9);
        Ok(())
    }
}
