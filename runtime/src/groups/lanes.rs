//! Several independent single-device leases. Only one worker per lane
//! may own the GPU. A measured parked bound includes the CUDA context,
//! application handles and any other memory which survives a handoff.
use super::*;

pub(crate) const LANE: &str = "VRAMSHIFT_LANE";

pub(crate) fn lane(value: &str) -> Result<(Option<u64>, u64)> {
    let (id, residual) = value
        .split_once(':')
        .context("Expected auto:PARKED_MIB or LANE:PARKED_MIB.")?;
    let id = if id == "auto" {
        None
    } else {
        let n = id.parse::<u64>()?;
        ensure!(
            (1..=32).contains(&n) && n.to_string() == id,
            "Use lane 1–32 or auto."
        );
        Some(n)
    };
    let n = residual.parse::<u64>()?;
    ensure!(
        (1..=20480).contains(&n) && n.to_string() == residual,
        "Use a measured parked bound in MiB."
    );
    Ok((id, n))
}

#[derive(Clone, Copy)]
pub(super) struct Member {
    pub slot: u64,
    pub peak: u64,
    pub parked: u64,
    rank: u8,
}

#[derive(Default, Clone)]
struct Lane {
    idle: u64,
    swing: u64,
    rank: u8,
    wire: Vec<String>,
}
impl Lane {
    fn add(&mut self, m: Member) {
        self.idle += m.parked;
        self.rank = self.rank.max(m.rank);
        self.swing = self.swing.max(m.peak - m.parked);
        self.wire.push(format!("{}:{}", m.peak, m.parked));
    }
}

#[derive(Default, Clone)]
struct Layout(BTreeMap<u64, Lane>);
impl Layout {
    fn charge(&self) -> u64 {
        self.0.values().map(|l| l.idle + l.swing).sum()
    }
    fn layout(&self) -> String {
        self.0
            .values()
            .map(|l| l.wire.join(","))
            .collect::<Vec<_>>()
            .join(" ")
    }
    fn assign(
        &mut self,
        request: Option<u64>,
        mut m: Member,
        cap: u64,
        free: u64,
    ) -> Result<Member> {
        ensure!(m.parked > 0 && m.parked <= m.peak, "Invalid parked bound.");
        let used = self.charge();
        // First preserve independence. If we cannot afford another lease,
        // share the lowest-priority lane that adds the least reserved space.
        let candidates = (1..=32).filter(|id| request.is_none_or(|slot| slot == *id));
        m.slot = candidates
            .filter_map(|id| {
                let existing = self.0.get(&id);
                let growth =
                    m.parked + (m.peak - m.parked).saturating_sub(existing.map_or(0, |l| l.swing));
                if used + growth > cap || (existing.is_none() && m.peak + 512 > free) {
                    return None;
                }
                Some((
                    existing.is_some(),
                    existing.map_or(0, |l| l.rank),
                    growth,
                    id,
                ))
            })
            .min()
            .context("No lane fits the measured peaks and parked bounds.")?
            .3;
        self.0.entry(m.slot).or_default().add(m);
        Ok(m)
    }
}

impl Router {
    pub(super) fn lane_status(&self) -> Option<(usize, u64)> {
        if self.lanes.is_empty() {
            return None;
        }
        let mut layout = Layout::default();
        for m in self.lanes.values() {
            layout.0.entry(m.slot).or_default().add(*m);
        }
        Some((layout.0.len(), layout.charge()))
    }

    #[allow(unused_mut)]
    pub(super) fn start_lane(
        &mut self,
        a: &App,
        state: &mut V,
        hw: &V,
        mut plan: Placement,
        spec: &str,
    ) -> Result<V> {
        ensure!(
            plan.mask == 1
                && self.all.len() == 1
                && (self.engines.is_empty() || !self.lanes.is_empty()),
            "Lanes require one GPU. Start a fresh session with a lane on every shared row."
        );
        ensure!(
            self.engines.len() < 2 || self.adaptive.concurrent,
            "Lanes are draining under pressure."
        );
        let (preferred, parked) = lane(spec)?;
        let peak = admission(a, cfg!(windows), 1)?.context("Missing measured peak.")?;
        let key = catalog::binding(a)?;
        let total = hw["total"].as_u64().context("Missing GPU total.")?;
        let free = hw["free"].as_u64().context("Missing free memory.")?;
        let initial = self.adaptive.initial;
        let cap = total.saturating_sub(1024).min(initial.saturating_sub(512));
        let mut layout = Layout::default();
        for m in self.lanes.values() {
            layout.0.entry(m.slot).or_default().add(*m);
        }
        let member = layout.assign(
            preferred,
            Member {
                slot: 0,
                peak,
                parked,
                rank: a["Rank"].parse()?,
            },
            cap,
            free,
        )?;
        let slot = member.slot;
        let existing = self.engines.contains_key(&slot);
        // Lean recomputes the complete layout independent of Rust placement.
        let verify = |p: &mut policy::Policy, now: u64| -> Result<()> {
            let vote = p.call(&format!(
                "lanes {total} {initial} {now} {peak} {}",
                layout.layout()
            ))?;
            ensure!(
                vote == layout.charge().to_string(),
                "Lane admission denied. Check GPU headroom."
            );
            Ok(())
        };
        if existing {
            // The layout was screened against the initial snapshot. A
            // live grant always waits for the real post-park observation.
            let engine = self.engines.get_mut(&slot).unwrap();
            if engine.occupied() {
                // A launch never grants permission to interrupt busy Linux work.
                #[cfg(unix)]
                let request = None;
                #[cfg(windows)]
                let request = Some(Request {
                    rank: member.rank,
                    since: Instant::now(),
                });
                engine.can_yield(request.as_ref(), state)?;
                engine.yield_group(request.as_ref(), state)?;
            }
        }
        let current = if existing {
            let sample = host::hardware()?;
            ensure!(
                inventory(&sample) == self.all && sample["total"] == total,
                "GPU changed while draining a lane."
            );
            sample["free"].as_u64().context("Missing free memory.")?
        } else {
            free
        };
        verify(self.adaptive.policy()?, current)?;
        #[cfg(windows)]
        for (_, engine) in self.engines.iter().filter(|(id, _)| **id != slot) {
            let (committed, locked) = engine.reserved();
            plan.reserved.0 += committed;
            plan.reserved.1 += locked;
        }
        let engine = self.engines.entry(slot).or_default();
        if !existing {
            engine.authorize_shared()?;
            #[cfg(windows)]
            {
                engine.partitioned = true;
            }
        }
        let mut v = engine.start(a, state, &plan)?;
        self.lanes.insert(key.clone(), member);
        self.adaptive
            .peaks
            .insert(key, (peak, concurrent::identity(a)));
        if self.engines.len() > 1 {
            self.adaptive.concurrent = true;
            self.adaptive.sample = None;
        }
        v["gpu_uuids"] = json!(plan.ids);
        v["lane"] = json!(slot);
        v["parked_bound_mib"] = json!(parked);
        v["admission_mib"] = json!(peak);
        Ok(v)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lane_settings_fail_closed() -> Result<()> {
        for invalid in [
            "auto", "0:1", "33:1", "auto:0", "auto:3:4", "+1:9", "01:512", "1:20481",
        ] {
            assert!(lane(invalid).is_err());
        }
        let mut app = catalog::normalize(serde_json::from_value(
            json!({"Id":"test","Name":"A","Adapter":"llama","File":"x","Folder":".","BudgetMiB":"4096"}),
        )?)?;
        for spec in [
            "VRAMSHIFT_LANE=auto:2",
            "VRAMSHIFT_LANE=1:4097\nVRAMSHIFT_WORKING_SET_MIB=4096",
            "VRAMSHIFT_LANE=1:1\nVRAMSHIFT_LANE=2:1\nVRAMSHIFT_WORKING_SET_MIB=4096",
        ] {
            app.insert("Variables".into(), spec.into());
            assert!(catalog::env_vars(&app, false).is_err());
        }
        app.insert(
            "Variables".into(),
            "VRAMSHIFT_WORKING_SET_MIB=4096\nVRAMSHIFT_LANE=auto:512".into(),
        );
        assert_eq!(catalog::env_vars(&app, false)?[LANE], "auto:512");
        app.insert("Exclusive".into(), "true".into());
        assert!(catalog::env_vars(&app, false).is_err());
        Ok(())
    }

    fn member(peak: u64, parked: u64, rank: u8) -> Member {
        Member {
            slot: 0,
            peak,
            parked,
            rank,
        }
    }
    #[test]
    fn auto_preserves_high_priority_and_charges_idle_tails() -> Result<()> {
        let mut set = Layout::default();
        assert_eq!(set.assign(None, member(2600, 400, 3), 7168, 7700)?.slot, 1);
        assert_eq!(set.assign(None, member(3900, 300, 1), 7168, 5100)?.slot, 2);
        assert_eq!(set.assign(None, member(4000, 500, 2), 7168, 1200)?.slot, 2);
        assert_eq!(set.charge(), 7000);
        let old = set.layout();
        assert!(set.assign(None, member(4000, 400, 3), 7168, 7700).is_err());
        assert!(set.assign(Some(3), member(256, 10, 3), 7600, 767).is_err());
        assert_eq!(set.layout(), old);
        assert_eq!(set.assign(None, member(256, 10, 3), 7600, 768)?.slot, 3);
        assert_eq!(set.charge(), 7256);
        Ok(())
    }

    #[test]
    fn three_slots_drain_even_after_one_yields() {
        let mut router = Router {
            all: vec!["card".into()],
            ..Default::default()
        };
        for slot in [1, 7, 32] {
            router.engines.entry(slot).or_default().owner = Some(format!("worker{slot}"));
        }
        router.adaptive.concurrent = true;
        assert!(!router.draining());
        router.adaptive.concurrent = false;
        assert!(router.draining());
        router.engines.get_mut(&7).unwrap().owner = None;
        assert!(router.draining());
        assert_eq!(router.conflicts(7), [1, 32]);
        router.engines.get_mut(&32).unwrap().owner = None;
        assert!(!router.draining());
        router.all.push("other".into());
        assert_eq!(router.physical(32), 32);
        assert!(!router.draining());
    }

    #[test]
    fn envelope_engine_agrees_with_lean() -> Result<()> {
        let exe = Path::new(env!("CARGO_MANIFEST_DIR")).join("../.lake/build/bin/vramshift-policy");
        if !exe.is_file() && env::var_os("VRAMSHIFT_TEST_LEAN").is_none() {
            return Ok(());
        }
        let mut p = policy::Policy::at(exe)?;
        for (total, free, peak, ram, expected) in [
            (8188, 4980, 3136, 9558, "ok"),
            (8188, 4980, 7510, 9558, "denied"),
            (8188, 512, 3136, 9558, "denied"),
            (8188, 8190, 3136, 9558, "denied"),
            (8188, 4000, 256, 6748, "denied"),
            (8188, 4000, 256, 6749, "ok"),
        ] {
            assert_eq!(
                p.call(&format!("park-budget {total} {free} {peak} {ram}"))?,
                expected
            );
        }
        let mut layout = Layout::default();
        for i in 0..32u64 {
            let m = member(300 + (i * 97) % 900, 10 + (i * 47) % 211, 1);
            layout.assign(Some(1 + (i % 5)), m, 50000, 50000)?;
            let vote = |free| format!("lanes 49152 48000 {free} {} {}", m.peak, layout.layout());
            assert_eq!(p.call(&vote(m.peak + 512))?, layout.charge().to_string());
            assert_eq!(p.call(&vote(m.peak + 511))?, "denied");
        }
        for bad in [
            "lanes 8192 7680 6000 3500 3700:500 3500:400",
            "lanes 8192 7680 6000 3500 3500:3501",
            "lanes 8192 9000 6000 3500 3500:300",
        ] {
            assert_eq!(p.call(bad)?, "denied");
        }
        Ok(())
    }
}
