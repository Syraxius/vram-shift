//! Offline suggestions only. Never execute a command from an application log.
use super::*;
mod balance;

fn fit(log: &str) -> Result<(u64, u64)> {
    let mut experts = None;
    let mut budget = None;
    let cache = Regex::new(r"^--moe-cache-mib\s+:\s+([0-9]+) \([0-9]+ free ")?;
    for line in log.lines() {
        let Some((_, info)) = line.split_once("common_moe_cache_fit:") else {
            continue;
        };
        let info = info.trim();
        if let Some(size) = info.strip_prefix("MoE cache arguments, ") {
            ensure!(experts.is_none(), "Expected a single fit run.");
            let size = size
                .strip_suffix(" MiB of experts in the CPU:")
                .context("Use a fresh --moe-cache-fit log without placement overrides.")?;
            experts = Some(size.parse::<u64>()?);
        } else if let Some(row) = cache.captures(info) {
            ensure!(
                experts.is_some() && budget.is_none(),
                "Unexpected cache report."
            );
            budget = Some(row[1].parse::<u64>()?);
        }
    }
    let total = experts.context("Missing llama.cpp expert size.")?;
    let available = budget.context("Expected a single-device fitted MoE cache budget.")?;
    ensure!(
        total > 0 && available > 0,
        "Expected a positive expert size and budget."
    );
    Ok((total, available))
}

fn suggest(layers: u64, total: u64, available: u64, host: u64) -> Result<V> {
    ensure!(host < layers, "Invalid placement response.");
    let mut flags = vec!["--moe-cache-fit".to_owned()];
    if host != 0 {
        flags.extend(["-ncmoe".to_owned(), host.to_string()]);
    }
    Ok(json!({
        "mode": if host == 0 {"native"} else {"partial_expert_cache"},
        "expert_mib":total, "cache_budget_mib":available, "expert_layers":layers,
        "host_expert_layers": (host != 0).then_some(host),
        "placement_args":flags
    }))
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Trial {
    case: String,
    elapsed_us: u64,
    #[serde(default)]
    first_token_us: Option<u64>,
    output_sha256: String,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    name: String,
    trials: Vec<Trial>,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Comparison {
    baseline: Profile,
    candidates: Vec<Profile>,
}

fn label(s: &str) -> bool {
    (1..=64).contains(&s.len())
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

impl Profile {
    fn phase_times(&self, total: u64) -> Result<V> {
        let mut sum = 0;
        for row in &self.trials {
            if let Some(first) = row.first_token_us {
                ensure!(
                    first > 0 && first <= row.elapsed_us,
                    "Invalid first token timing."
                );
                sum += first;
            }
        }
        if sum == 0 {
            return Ok(V::Null);
        }
        ensure!(
            self.trials.iter().all(|t| t.first_token_us.is_some()),
            "Incomplete first token timings."
        );
        Ok(json!({"first_token_us":sum,"after_first_us":total-sum}))
    }

    fn total(&self) -> Result<u64> {
        ensure!(label(&self.name), "Invalid profile name.");
        ensure!(
            (3..=1024).contains(&self.trials.len()),
            "Expected 3 to 1024 paired trials."
        );
        let mut seen = std::collections::HashSet::new();
        let mut sum = 0;
        for trial in &self.trials {
            ensure!(
                label(&trial.case) && seen.insert(&trial.case),
                "Invalid or repeated case."
            );
            ensure!(
                (1..=86_400_000_000).contains(&trial.elapsed_us),
                "Expected microseconds up to one day."
            );
            ensure!(
                trial.output_sha256.len() == 64
                    && trial.output_sha256.bytes().all(|b| b.is_ascii_hexdigit()),
                "Expected a SHA-256 digest for each case."
            );
            sum += trial.elapsed_us;
        }
        Ok(sum)
    }
}

fn compare(data: Comparison, mut decide: impl FnMut(&str) -> Result<String>) -> Result<V> {
    let base = data.baseline;
    let total = base.total()?;
    let base_phases = base.phase_times(total)?;
    let n = base.trials.len();
    ensure!(
        (1..=32).contains(&data.candidates.len()),
        "Expected 1 to 32 candidates."
    );
    let mut seen = std::collections::HashSet::from([&base.name]);
    let mut results = Vec::new();
    let mut best = (&base.name, total);
    for candidate in &data.candidates {
        let us = candidate.total()?;
        let phases = candidate.phase_times(us)?;
        ensure!(
            base_phases.is_null() == phases.is_null(),
            "Phase measurements must match."
        );
        ensure!(seen.insert(&candidate.name), "Repeated profile name.");
        ensure!(candidate.trials.len() == n, "Incomplete trial pairs.");
        let (mut wins, mut mismatches, mut slow) = (0, 0, 0);
        for (a, b) in base.trials.iter().zip(&candidate.trials) {
            ensure!(
                a.case == b.case,
                "Expected identical case IDs in the same order."
            );
            wins += usize::from(b.elapsed_us < a.elapsed_us);
            mismatches += usize::from(!a.output_sha256.eq_ignore_ascii_case(&b.output_sha256));
            slow += usize::from(10 * b.elapsed_us > 11 * a.elapsed_us);
        }
        // Only bounded numbers cross the policy pipe. Never execute a profile.
        let reply = decide(&format!(
            "prefer-profile {total} {us} {n} {wins} {mismatches} {slow}"
        ))?;
        ensure!(
            matches!(reply.as_str(), "yes" | "no"),
            "Invalid profile decision."
        );
        let phase_ok = if !phases.is_null() {
            let first = &base_phases["first_token_us"];
            let token = &phases["first_token_us"];
            let phase_reply = decide(&format!("phase-guard {total} {first} {us} {token}"))?;
            ensure!(
                matches!(phase_reply.as_str(), "yes" | "no"),
                "Invalid phase decision."
            );
            phase_reply == "yes"
        } else {
            true
        };
        let eligible = reply == "yes" && phase_ok;
        if eligible && us < best.1 {
            best = (&candidate.name, us);
        }
        results.push(
            json!({"name":candidate.name, "total_us":us, "wins":wins, "phases":phases,
            "output_mismatches":mismatches, "over_10pct_slower":slow, "phase_ok":phase_ok, "eligible":eligible}),
        );
    }
    Ok(
        json!({"baseline":base.name,"baseline_us":total,"baseline_phases":base_phases,"pairs":n,"candidates":results,
        "recommended":best.0, "recommended_us":best.1}),
    )
}

/// Require the same candidate to qualify on independently supplied rounds.
/// Protect interactive latency as well as total reply time.
fn confirm(left: V, right: V) -> Result<V> {
    ensure!(
        left["baseline"] == right["baseline"],
        "Baseline changed between rounds."
    );
    ensure!(
        left["baseline_phases"].is_null() == right["baseline_phases"].is_null(),
        "Phase measurements must match across rounds."
    );
    let mut confirmed = left["baseline"].clone();
    let mut best_us = u64::MAX;
    let mut accepted = Vec::new();
    let second = right["candidates"]
        .as_array()
        .context("Missing second comparison.")?;
    for a in left["candidates"]
        .as_array()
        .context("Missing first comparison.")?
    {
        if let Some(b) = second.iter().find(|b| b["name"] == a["name"]) {
            if a["eligible"] == true && b["eligible"] == true {
                accepted.push(a["name"].clone());
                let us = a["total_us"].as_u64().context("Missing time.")?
                    + b["total_us"].as_u64().context("Missing time.")?;
                if us < best_us {
                    confirmed = a["name"].clone();
                    best_us = us;
                }
            }
        }
    }
    Ok(json!({"recommended":confirmed,"qualified":accepted,"rounds":[left,right]}))
}

fn sweep(host: u64, layers: u64) -> Vec<V> {
    let mut choices = vec![json!({"name":"native","args":["--moe-cache-fit"]})];
    if host == 0 {
        return choices;
    }
    let step = (layers / 10).max(1);
    for batch in [512, 1024, 2048] {
        for n in [0, host, host.saturating_sub(step), host + step] {
            if n >= layers {
                continue;
            }
            let name = if n == 0 {
                format!("native-{batch}")
            } else {
                format!("host-{n}-{batch}")
            };
            if choices.iter().any(|p| p["name"] == name) {
                continue;
            }
            let mut args = vec![
                "--moe-cache-fit".to_owned(),
                "-b".into(),
                batch.to_string(),
                "-ub".into(),
                batch.to_string(),
            ];
            if n > 0 {
                args.extend(["-ncmoe".to_owned(), n.to_string()]);
            }
            choices.push(json!({"name":name,"args":args}));
        }
    }
    choices
}

pub fn run(args: &[String]) -> Result<V> {
    match args {
        [op, n, pool] if op == "cpus" => return planning::cpus(n.parse()?, pool),
        [op, path, fixed, peer] if op == "capacity" => {
            let (layers, unit) = inspection::inspect(path.as_ref())?.expert_units()?;
            return planning::capacity(layers, unit, fixed.parse()?, peer.parse()?);
        }
        [op, count, unit, fixed, peer] if op == "capacity" => {
            return planning::capacity(count.parse()?, unit.parse()?, fixed.parse()?, peer.parse()?)
        }
        _ => (),
    }
    if let [command, first, second] = args {
        if command == "pair-key" {
            return concurrent::local_key(first, second);
        }
        if command == "confirm" {
            ensure!(first != second, "Expected two independent comparisons.");
            let a: Comparison = read_json_as(first.as_ref())?;
            let b: Comparison = read_json_as(second.as_ref())?;
            let ids: std::collections::HashSet<_> =
                a.baseline.trials.iter().map(|t| &t.case).collect();
            ensure!(
                b.baseline.trials.iter().all(|t| !ids.contains(&t.case)),
                "Use distinct case IDs across rounds."
            );
            let mut policy = policy::Policy::new()?;
            let left = compare(a, |cmd| policy.call(cmd))?;
            let right = compare(b, |cmd| policy.call(cmd))?;
            return confirm(left, right);
        }
    }
    if let [command, path] = args {
        if command == "balance" {
            return balance::run(path);
        }
        if command == "pair" {
            let pair: concurrent::Study = read_json_as(path.as_ref())?;
            return pair.evaluate(&mut policy::Policy::new()?);
        }
        if command == "inspect" {
            return Ok(serde_json::to_value(inspection::inspect(path.as_ref())?)?);
        }
        if command == "compare" {
            let data = read_json_as(path.as_ref())?;
            let mut policy = policy::Policy::new()?;
            return compare(data, |cmd| policy.call(cmd));
        }
    }
    let [engine, path, option, count] = args else {
        bail!(
            "Expected tune balance, inspect, compare, confirm, pair, pair-key, sweep or llama. See --help."
        )
    };
    ensure!(
        matches!(engine.as_str(), "llama" | "sweep")
            && matches!(option.as_str(), "--layers" | "--model"),
        "Expected llama LOG (--model GGUF | --layers N)."
    );
    let log = read_limited(path.as_ref())?;
    let (total, available) = fit(&String::from_utf8_lossy(&log))?;
    let layers = if option == "--model" {
        inspection::inspect(count.as_ref())?.layers_for_fit(total)?
    } else {
        count.parse::<u64>()?
    };
    ensure!(
        (1..=4096).contains(&layers),
        "Expected 1 to 4096 uniform expert layers."
    );
    let host = policy::Policy::new()?
        .call(&format!("expert-fit {layers} {total} {available}"))?
        .parse()?;
    let mut plan = suggest(layers, total, available, host)?;
    if engine == "sweep" {
        plan["trials"] = json!(sweep(host, layers));
    }
    Ok(plan)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn profile(name: &str, us: [u64; 3]) -> Profile {
        Profile {
            name: name.into(),
            trials: us
                .iter()
                .enumerate()
                .map(|(i, time)| Trial {
                    case: format!("case-{i}"),
                    elapsed_us: *time,
                    first_token_us: None,
                    output_sha256: format!("{i:064x}"),
                })
                .collect(),
        }
    }

    #[test]
    fn comparison_round_trip_with_live_policy() -> Result<()> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
        let exe = root.join(".lake/build/bin/vramshift-policy");
        if !exe.is_file() && env::var_os("VRAMSHIFT_TEST_LEAN").is_none() {
            return Ok(());
        }
        let mut policy = policy::Policy::at(exe)?;
        let mut data: Comparison = read_json_as(&root.join("evidence/paired-handoffs.json"))?;
        let baseline = data.baseline.name.clone();
        // An apparent speed record with a wrong result must never win.
        data.candidates.truncate(1);
        for trial in &mut data.candidates[0].trials {
            trial.elapsed_us = 1;
        }
        data.candidates[0].trials[1].output_sha256 = "0".repeat(64);
        let result = compare(data, |cmd| policy.call(cmd))?;
        assert_eq!(result["recommended"], baseline);
        assert_eq!(result["candidates"][0]["output_mismatches"], 1);
        Ok(())
    }

    #[test]
    fn uses_pairs_and_rejects_fast_but_incorrect_profiles() {
        let mut different = profile("different", [1; 3]);
        different.trials[2].output_sha256 = "a".repeat(64);
        let data = Comparison {
            baseline: profile("native", [100; 3]),
            candidates: vec![
                different,
                profile("spike", [1, 111, 1]),
                profile("ok", [80, 110, 80]),
                profile("better", [80; 3]),
            ],
        };
        let report = compare(data, |cmd| {
            Ok(match cmd {
                "prefer-profile 300 3 3 3 1 0" | "prefer-profile 300 113 3 2 0 1" => "no",
                "prefer-profile 300 270 3 2 0 0" | "prefer-profile 300 240 3 3 0 0" => "yes",
                _ => panic!("{cmd}"),
            }
            .to_owned())
        })
        .unwrap();
        assert_eq!(report["recommended"], "better");
        assert_eq!(report["recommended_us"], 240);
    }

    #[test]
    fn keeps_baseline_and_validates_input() {
        let input = || Comparison {
            baseline: profile("native", [100; 3]),
            candidates: vec![profile("other", [99; 3])],
        };
        let report = compare(input(), |_| Ok("no".to_owned())).unwrap();
        assert_eq!(report["recommended"], "native");
        assert!(compare(input(), |_| Ok("unknown".to_owned())).is_err());
        for i in 0..8 {
            let mut data = input();
            let p = &mut data.candidates[0];
            match i {
                0 => p.name = "native".into(),
                1 => p.trials[0].elapsed_us = 0,
                2 => p.trials[0].elapsed_us = u64::MAX,
                3 => p.trials[0].output_sha256 = "x".repeat(64),
                4 => p.trials[0].case = "case-2".into(),
                5 => p.trials.swap(0, 1),
                6 => p.trials.truncate(2),
                _ => p.name = "a\\b".into(),
            }
            assert!(compare(data, |_| panic!("sent malformed comparison")).is_err());
        }
    }
    const LOG: &str = "I common_moe_cache_fit: MoE cache arguments, 25200 MiB of experts in the CPU:\r\nI common_moe_cache_fit:   --moe-cache-mib  : 19490 (23036 free ...)\r\n";

    #[test]
    fn reads_only_fit_numbers() {
        assert_eq!(fit(LOG).unwrap(), (25200, 19490));
        assert!(fit(&LOG.repeat(2)).is_err());
        assert!(fit(&LOG.replace("experts", "weights")).is_err());
        assert!(fit(&LOG.replace("19490", "0")).is_err());
        assert!(fit(&LOG.replace("19490", "100 --port 1")).is_err());
        assert!(fit(&LOG.replace("23036 free", "what 2 devices have free")).is_err());
        assert!(fit("no fit summary").is_err());
    }

    #[test]
    fn placement_never_changes_context_or_precision() {
        let plan = suggest(40, 25200, 19490, 19).unwrap();
        assert_eq!(
            plan["placement_args"],
            json!(["--moe-cache-fit", "-ncmoe", "19"])
        );
        assert!(suggest(40, 25200, 19490, 40).is_err());
        let fallback = suggest(40, 25200, 8000, 0).unwrap();
        assert_eq!(fallback["placement_args"], json!(["--moe-cache-fit"]));
        assert_eq!(fallback["host_expert_layers"], V::Null);
    }

    #[test]
    fn sweep_preserves_capacity_and_uses_only_supported_flags() {
        for (layers, host) in [(1, 0), (2, 1), (40, 19), (4096, 4095)] {
            let plans = sweep(host, layers);
            let mut seen = std::collections::HashSet::new();
            assert_eq!(plans[0]["args"], json!(["--moe-cache-fit"]));
            for plan in &plans {
                assert!(seen.insert(plan["name"].as_str().unwrap()));
                let args = plan["args"].as_array().unwrap();
                assert_eq!(args[0], "--moe-cache-fit");
                if args.len() > 1 {
                    assert_eq!(args[1], "-b");
                    assert_eq!(args[3], "-ub");
                    assert_eq!(args[2], args[4]);
                    assert!(matches!(args[2].as_str().unwrap(), "512" | "1024" | "2048"));
                }
                if args.len() > 5 {
                    assert_eq!(args[5], "-ncmoe");
                    let n = args[6].as_str().unwrap().parse::<u64>().unwrap();
                    assert!(n > 0 && n < layers);
                }
            }
        }
    }

    #[test]
    fn phase_regression_and_unconfirmed_winner_are_rejected() -> Result<()> {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("..");
        let exe = root.join(".lake/build/bin/vramshift-policy");
        if !exe.is_file() && env::var_os("VRAMSHIFT_TEST_LEAN").is_none() {
            return Ok(());
        }
        let mut policy = policy::Policy::at(exe)?;
        let timed = |name, total, first| {
            let mut p = profile(name, [total; 3]);
            for t in &mut p.trials {
                t.first_token_us = Some(first);
            }
            p
        };
        let mut round = |extra| {
            compare(
                Comparison {
                    baseline: timed("native", 100, 40),
                    candidates: vec![
                        timed("balanced", 85, 35),
                        timed("slow-start", 75, 45),
                        timed("slow-end", 79, 10),
                        timed("unstable", extra, 31),
                    ],
                },
                |cmd| policy.call(cmd),
            )
        };
        let a = round(70)?;
        let b = round(99)?;
        assert_eq!(a["recommended"], "unstable");
        assert_eq!(a["candidates"][1]["phase_ok"], false);
        assert_eq!(a["candidates"][2]["phase_ok"], false);
        let result = confirm(a, b)?;
        assert_eq!(result["qualified"], json!(["balanced"]));
        assert_eq!(result["recommended"], "balanced");
        let mut partial = timed("partial", 80, 36);
        partial.trials[0].first_token_us = None;
        assert!(partial.phase_times(240).is_err());
        assert!(timed("bad", 80, 81).phase_times(240).is_err());
        Ok(())
    }
}
