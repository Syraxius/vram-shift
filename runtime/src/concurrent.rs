//! Screen two rounds of paired work before the router considers a shared grant.
//! No app commands or workload content are loaded from a measurement file.
use super::*;
use catalog::App;
use serde::Deserialize;
use std::collections::HashSet;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Timing {
    // All offsets use a common origin, the background submission.
    ready_us: u64,
    sent_us: u64,
    first_us: u64,
    reply_us: u64,
    background_us: u64,
    free_mib: u64,
    outputs: [String; 2],
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    case: String,
    serial: Timing,
    concurrent: Timing,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Study {
    key: String,
    #[serde(default)]
    max_wait_us: Option<u64>,
    #[serde(default)]
    max_background_us: Option<u64>,
    rounds: [Vec<Case>; 2],
}

fn digest(s: &str) -> bool {
    s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit())
}

impl Timing {
    fn validate(&self, serial: bool) -> Result<()> {
        ensure!(
            0 < self.ready_us
                && self.ready_us <= self.sent_us
                && self.sent_us < self.first_us
                && self.first_us <= self.reply_us
                && self.ready_us < self.background_us
                && (self.background_us <= self.sent_us) == serial
                && self.finish() <= 86_400_000_000
                && self.outputs.iter().all(|s| digest(s))
                && self.free_mib <= 1 << 24,
            "Expected valid output digests and ordered timestamps for serial and overlapping jobs."
        );
        Ok(())
    }

    fn finish(&self) -> u64 {
        self.background_us.max(self.reply_us)
    }

    fn wait(&self) -> u64 {
        self.first_us - self.ready_us
    }
}

fn round(
    study: &Study,
    cases: &[Case],
    ids: &mut HashSet<String>,
    policy: &mut policy::Policy,
) -> Result<V> {
    ensure!(
        (3..=128).contains(&cases.len()),
        "Use 3 to 128 pairs per round."
    );
    let (mut base, mut elapsed, mut before, mut after) = (0, 0, 0, 0);
    let (mut changed, mut wins, mut outliers) = (0, 0, 0);
    let mut free = u64::MAX;
    let (mut max_wait, mut max_background) = (0, 0);
    for case in cases {
        ensure!(
            (1..=64).contains(&case.case.len())
                && case
                    .case
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"_-.".contains(&c))
                && ids.insert(case.case.clone()),
            "Use distinct case IDs in both rounds."
        );
        let (a, b) = (&case.serial, &case.concurrent);
        a.validate(true)?;
        b.validate(false)?;
        base += a.finish();
        elapsed += b.finish();
        before += a.wait();
        after += b.wait();
        free = free.min(b.free_mib);
        max_wait = max_wait.max(b.wait());
        max_background = max_background.max(b.background_us);
        wins += usize::from(b.finish() < a.finish());
        changed += usize::from(
            a.outputs
                .iter()
                .zip(&b.outputs)
                .any(|(x, y)| !x.eq_ignore_ascii_case(y)),
        );
        outliers += usize::from(10 * b.finish() > 11 * a.finish() || 10 * b.wait() > 11 * a.wait());
    }
    let n = cases.len();
    let decision = policy.call(&format!(
        "pair-round {base} {elapsed} {n} {wins} {changed} {outliers} {before} {after} {free}"
    ))?;
    ensure!(
        matches!(decision.as_str(), "yes" | "no"),
        "Invalid concurrency decision."
    );
    let mut result = json!({"cases":n,"serial_us":base,"concurrent_us":elapsed,"wins":wins,
        "serial_wait_us":before,"concurrent_wait_us":after,"min_free_mib":free,
        "changed":changed,"outliers":outliers,"qualified":decision=="yes"});
    if study.max_wait_us.is_some() || study.max_background_us.is_some() {
        let wait = study.max_wait_us.unwrap_or(0);
        let image = study.max_background_us.unwrap_or(0);
        let ok = policy.call(&format!(
            "within {wait} {image} {max_wait} {max_background}"
        ))?;
        ensure!(
            matches!(ok.as_str(), "yes" | "no"),
            "Invalid timing decision."
        );
        result["limits"] = json!({"passed":ok=="yes","worst_wait_us":max_wait,
            "worst_background_us":max_background});
        result["qualified"] = json!(decision == "yes" && ok == "yes");
    }
    Ok(result)
}

impl Study {
    pub fn evaluate(&self, policy: &mut policy::Policy) -> Result<V> {
        ensure!(digest(&self.key), "Expected the ordered pair key.");
        for limit in [self.max_wait_us, self.max_background_us]
            .into_iter()
            .flatten()
        {
            ensure!(
                (1..=86_400_000_000).contains(&limit),
                "Set positive timing limits up to one day."
            );
        }
        let mut ids = HashSet::new();
        let a = round(self, &self.rounds[0], &mut ids, policy)?;
        let b = round(self, &self.rounds[1], &mut ids, policy)?;
        let eligible = a["qualified"] == true && b["qualified"] == true;
        Ok(json!({"qualified":eligible,"rounds":[a,b]}))
    }

    pub fn gate(&self, policy: &mut policy::Policy, key: &str) -> Result<String> {
        ensure!(
            self.key == key,
            "Measured pair changed. Recheck the launch order, profiles and GPU."
        );
        let result = self.evaluate(policy)?;
        let vote = |i: usize| {
            if result["rounds"][i]["qualified"] == true {
                "yes"
            } else {
                "no"
            }
        };
        Ok(format!("pair-admit {} {}", vote(0), vote(1)))
    }
}

// Hash effective launch definitions individually. The guardian retains the
// first definition as launched, even if its catalog entry is edited later.
pub fn identity(a: &App) -> String {
    catalog::revision(std::slice::from_ref(a))
}

pub fn key(first: &str, second: &str, hw: &V) -> Result<String> {
    ensure!(
        hw["cards"].as_array().is_some_and(|cards| cards.len() == 1),
        "Measured overlap requires a single physical GPU."
    );
    let board = hw["uuid"].as_str().context("Missing GPU identity.")?;
    let driver = hw["driver"].as_str().context("Missing driver.")?;
    let total = hw["total"].as_u64().context("Missing capacity.")?;
    Ok(sha(&serde_json::to_vec(&json!([
        "pair-v1",
        env::consts::OS,
        env!("CARGO_PKG_VERSION"),
        board,
        driver,
        total,
        first,
        second
    ]))?))
}

pub fn local_key(a: &str, b: &str) -> Result<V> {
    let _guard = lock("catalog.lock")?;
    let rows = catalog::load(&data()?, false)?;
    let first = catalog::get(&rows, a)?;
    let second = catalog::get(&rows, b)?;
    ensure!(
        a != b && catalog::binding(first)? != catalog::binding(second)?,
        "Choose two distinct apps without a port conflict."
    );
    let hw = host::hardware()?;
    for app in [first, second] {
        ensure!(
            groups::admission(app, cfg!(windows), 1)?.is_some(),
            "Both apps need bounded shared profiles with Exclusive off."
        );
    }
    Ok(
        json!({"key":key(&identity(first), &identity(second), &hw)?,"revision":catalog::revision(&rows)}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn timing(start: u64, first: u64, done: u64) -> V {
        json!({"ready_us":20,"sent_us":start,"first_us":first,"reply_us":done,
        "background_us":60,"free_mib":800,"outputs":["a".repeat(64),"b".repeat(64)]})
    }
    fn study() -> V {
        let samples = |n| {
            (0..4)
                .map(|i| {
                    json!({"case":format!("s{n}-{i}"),
            "serial":timing(60,75,100),"concurrent":timing(21,41,55)})
                })
                .collect::<Vec<_>>()
        };
        json!({"key":"c".repeat(64),"rounds":[samples(1),samples(2)]})
    }

    #[test]
    fn pair_key_changes_only_with_settings_or_device() -> Result<()> {
        let mut hw = json!({"cards":[{}],"uuid":"id","total":8192,"free":7900,"driver":"v1"});
        let first = App::from([("Id".into(), "a".into())]);
        let second = App::from([("Id".into(), "b".into())]);
        let a = identity(&first);
        let b = identity(&second);
        let original = key(&a, &b, &hw)?;
        hw["free"] = json!(2000);
        assert_eq!(original, key(&a, &b, &hw)?);
        assert_ne!(original, key(&b, &a, &hw)?);
        let mut changed = first;
        changed.insert("Arguments".into(), "new".into());
        assert_ne!(original, key(&identity(&changed), &b, &hw)?);
        hw["driver"] = json!("v2");
        assert_ne!(original, key(&a, &b, &hw)?);
        hw["cards"] = json!([{}, {}]);
        assert!(key(&a, &b, &hw).is_err());
        Ok(())
    }

    #[test]
    fn pair_observations_must_actually_overlap() {
        let mut x: Timing = serde_json::from_value(timing(60, 75, 100)).unwrap();
        assert!(x.validate(true).is_ok());
        assert!(x.validate(false).is_err());
        x.sent_us = 59;
        assert!(x.validate(false).is_ok());
        assert!(x.validate(true).is_err());
        x.ready_us = 61;
        assert!(x.validate(false).is_err());
        x.ready_us = 20;
        x.reply_us = 86_400_000_001;
        assert!(x.validate(false).is_err());
    }

    #[test]
    fn pair_votes_and_live_admission() -> Result<()> {
        let exe = Path::new(env!("CARGO_MANIFEST_DIR")).join("../.lake/build/bin/vramshift-policy");
        if !exe.is_file() && env::var_os("VRAMSHIFT_TEST_LEAN").is_none() {
            return Ok(());
        }
        let mut p = policy::Policy::at(exe)?;
        let expected = "c".repeat(64);
        let baseline: Study = serde_json::from_value(study())?;
        assert!(baseline.gate(&mut p, "old").is_err());
        let gate = baseline.gate(&mut p, &expected)?;
        assert_eq!(gate, "pair-admit yes yes");
        let mut limited: Study = serde_json::from_value(study())?;
        limited.max_wait_us = Some(21);
        limited.max_background_us = Some(60);
        assert_eq!(limited.gate(&mut p, &expected)?, gate);
        limited.rounds[1][2].concurrent.first_us = 42;
        assert_eq!(limited.gate(&mut p, &expected)?, "pair-admit yes no");
        limited.max_background_us = Some(59);
        assert_eq!(limited.gate(&mut p, &expected)?, "pair-admit no no");
        limited.max_wait_us = Some(0);
        assert!(limited.evaluate(&mut p).is_err());
        assert_eq!(p.call("capacity 8192 7680 4096 2048 257 20")?, "3072 3");
        assert_eq!(p.call("cpu-select 3 0,4,1,5")?, "0,4,1");
        // Finishing the reply before the background cannot end the measurement.
        assert_eq!(
            baseline.evaluate(&mut p)?["rounds"][0]["concurrent_us"],
            240
        );
        assert_eq!(p.call(&format!("{gate} 8192 7800 4608 3072 4096"))?, "ok");
        assert_eq!(
            p.call(&format!("{gate} 8192 7800 4607 3072 4096"))?,
            "denied"
        );
        for (field, value) in [
            ("outputs", json!(["a".repeat(64), "d".repeat(64)])),
            ("outputs", json!(["e".repeat(64), "b".repeat(64)])),
            ("free_mib", json!(511)),
            ("background_us", json!(115)),
        ] {
            let mut data = study();
            data["rounds"][1][1]["concurrent"][field] = value;
            let bad: Study = serde_json::from_value(data)?;
            let denied = bad.gate(&mut p, &expected)?;
            assert_eq!(denied, "pair-admit yes no");
            assert_eq!(
                p.call(&format!("{denied} 8192 7800 6000 3072 4096"))?,
                "denied"
            );
        }
        let mut data = study();
        data["rounds"][0][0]["concurrent"] = timing(30, 83, 95);
        let slow: Study = serde_json::from_value(data.clone())?;
        assert_eq!(slow.gate(&mut p, &expected)?, "pair-admit no yes");
        data["rounds"][1][2]["case"] = json!("s1-0");
        let reused: Study = serde_json::from_value(data)?;
        assert!(reused.evaluate(&mut p).is_err());
        Ok(())
    }
}
