//! Physical devices arbitrate ownership. Logical ordinals stay private to
//! each process, including two processes enumerating the same set in reverse.
use super::*;
#[cfg(unix)]
use crate::linux::Engine;
#[cfg(windows)]
use crate::windows::Engine;
use catalog::App;
use std::collections::BTreeMap;
mod lanes;
pub(crate) use lanes::{lane, LANE};

pub fn uuid(s: &str) -> Result<String> {
    let raw = s
        .strip_prefix("GPU-")
        .context("Expected a physical GPU UUID.")?;
    let id = uuid::Uuid::parse_str(raw).context("Invalid GPU UUID.")?;
    ensure!(
        raw.eq_ignore_ascii_case(&id.to_string()),
        "Use a full GPU UUID."
    );
    Ok(format!("GPU-{id}"))
}

// Run in a fresh child so a row's CUDA_DEVICE_ORDER and visibility are
// interpreted by the driver, without changing the supervisor's environment.
pub fn cuda_order() -> Result<V> {
    type Init = unsafe extern "system" fn(u32) -> i32;
    type Count = unsafe extern "system" fn(*mut i32) -> i32;
    type Get = unsafe extern "system" fn(*mut i32, i32) -> i32;
    type Id = unsafe extern "system" fn(*mut [u8; 16], i32) -> i32;
    let mut ids = Vec::new();
    // SAFETY: driver ABI writes one int / 16-byte CUuuid per call. No
    // contexts or user code are loaded. The library owns all symbols.
    unsafe {
        let lib = libloading::Library::new(if cfg!(windows) {
            "nvcuda.dll"
        } else {
            "libcuda.so.1"
        })?;
        let mut n = 0;
        ensure!(
            lib.get::<Init>(b"cuInit\0")?(0) == 0
                && lib.get::<Count>(b"cuDeviceGetCount\0")?(&mut n) == 0
                && (1..=64).contains(&n),
            "No visible CUDA devices."
        );
        let get = lib.get::<Get>(b"cuDeviceGet\0")?;
        let id = lib.get::<Id>(b"cuDeviceGetUuid_v2\0")?;
        for i in 0..n {
            let mut d = 0;
            let mut bytes = [0u8; 16];
            ensure!(
                get(&mut d, i) == 0 && id(&mut bytes, d) == 0,
                "Cannot identify CUDA device."
            );
            ids.push(format!("GPU-{}", uuid::Uuid::from_bytes(bytes)));
        }
    }
    Ok(json!(ids))
}
fn visible(mask: Option<&str>, order: Option<&str>, all: &[String]) -> Result<Vec<String>> {
    if let Some(s) = mask {
        let parts = s.split(',').collect::<Vec<_>>();
        ensure!(
            parts.len() <= all.len() && parts.iter().all(|p| !p.is_empty() && p.trim() == *p),
            "Invalid CUDA device list."
        );
        if parts.iter().all(|p| p.starts_with("GPU-")) {
            return parts.into_iter().map(uuid).collect();
        }
        ensure!(
            parts.iter().all(|p| p
                .parse::<usize>()
                .is_ok_and(|i| i < all.len() && i.to_string() == *p)),
            "Use CUDA ordinals or full physical GPU UUIDs."
        );
    }
    if all.len() == 1 {
        return Ok(all.to_vec());
    }
    let mut cmd = Command::new(env::current_exe()?);
    if let Some(s) = mask {
        cmd.env("CUDA_VISIBLE_DEVICES", s);
    }
    if let Some(s) = order {
        cmd.env("CUDA_DEVICE_ORDER", s);
    }
    let mut probe = silent(cmd.arg("--device-order"))
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()?;
    let start = Instant::now();
    while probe.try_wait()?.is_none() {
        if start.elapsed() > Duration::from_secs(10) {
            let _ = probe.kill();
            let _ = probe.wait();
            bail!("CUDA device discovery timed out.");
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    let out = probe.wait_with_output()?;
    ensure!(
        out.status.success(),
        "Cannot resolve CUDA device order. Check GPU visibility."
    );
    let ids: Vec<String> = serde_json::from_value(read_order(&out.stdout)?)?;
    ensure!(
        mask.is_none_or(|m| m.split(',').count() == ids.len()),
        "CUDA rejected part of the device list."
    );
    Ok(ids)
}
fn read_order(bytes: &[u8]) -> Result<V> {
    Ok(serde_json::from_slice::<V>(bytes)?["result"].take())
}
pub fn inventory(hw: &V) -> Vec<String> {
    let mut ids = hw["cards"]
        .as_array()
        .unwrap()
        .iter()
        .map(|d| d["uuid"].as_str().unwrap().to_owned())
        .collect::<Vec<_>>();
    ids.sort();
    ids
}
fn mask_of(all: &[String], ids: &[String]) -> Result<u64> {
    ensure!(!ids.is_empty(), "Empty CUDA device group.");
    let mut mask = 0;
    for id in ids {
        let i = all
            .iter()
            .position(|v| v == id)
            .context("Selected GPU is absent or unsupported.")?;
        let bit = 1u64 << i;
        ensure!(mask & bit == 0, "Repeated GPU in device list.");
        mask |= bit;
    }
    Ok(mask)
}

#[derive(Clone, serde::Serialize, serde::Deserialize)]
pub struct Placement {
    pub ids: Vec<String>,
    pub mask: u64,
    pub multi_host: bool,
    #[cfg(windows)]
    pub reserved: (u64, u64),
}
impl Placement {
    pub fn plan(a: &App, all: &[String]) -> Result<Self> {
        let vars = catalog::env_vars(a, false)?;
        let inherit = env::var("CUDA_VISIBLE_DEVICES").ok();
        let row = vars.get("CUDA_VISIBLE_DEVICES").map(String::as_str);
        let ids = visible(
            row.or(inherit.as_deref()),
            vars.get("CUDA_DEVICE_ORDER").map(String::as_str),
            all,
        )?;
        let mask = mask_of(all, &ids)?;
        if let Some(outer) = inherit.as_deref() {
            let scope = visible(Some(outer), None, all)?;
            ensure!(
                mask & !mask_of(all, &scope)? == 0,
                "Row exceeds the supervisor's CUDA visibility."
            );
        }
        if all.len() > 1 {
            ensure!(
                !a["Arguments"].contains("--cuda-device"),
                "Use GPU order instead of --cuda-device. The app must preserve CUDA visibility."
            );
            ensure!(
                !vars.contains_key("VRAMSHIFT_CHECKPOINT"),
                "Stream storage and managed memory need a single-GPU host. Use the driver checkpoint path."
            );
        }
        Ok(Self {
            ids,
            mask,
            multi_host: all.len() > 1,
            #[cfg(windows)]
            reserved: (0, 0),
        })
    }
    pub fn cards<'a>(&self, hw: &'a V) -> Result<Vec<&'a V>> {
        self.ids
            .iter()
            .map(|id| {
                hw["cards"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|c| c["uuid"] == *id)
                    .context("Original GPU is unavailable.")
            })
            .collect()
    }
}

#[derive(Clone)]
pub struct Request {
    pub rank: u8,
    pub since: Instant,
    #[cfg(unix)]
    pub llama: bool,
}

// Slot zero is a second independent lease on physical mask 1. It exists
// only on a single-device host after an explicit joint admission decision.
const COMPANION: u64 = 0;

#[derive(Default)]
struct Adaptive {
    // The launch digest stays attached to the worker, independent of later catalog edits.
    peaks: BTreeMap<String, (u64, String)>,
    initial: u64,
    concurrent: bool,
    sample: Option<Instant>,
    pressure: u64,
    policy: Option<policy::Policy>,
}

/// CUDA budgets limit tracked data, so allow extra workspace for each server.
/// An explicit working set already includes workspace. An unbounded app
/// cannot be sized from a single idle sample.
pub(crate) fn admission(a: &App, windows: bool, cards: usize) -> Result<Option<u64>> {
    if cards != 1 || a["Standalone"] != "false" || a.contains_key("Exclusive") {
        return Ok(None);
    }
    let vars = catalog::env_vars(a, false)?;
    if let Some(peak) = vars.get("VRAMSHIFT_WORKING_SET_MIB") {
        return Ok(Some(peak.parse()?));
    }
    if windows
        && matches!(a["Adapter"].as_str(), "llama" | "comfy")
        && !vars.contains_key("VRAMSHIFT_HOST_MIB")
        && !vars.contains_key("VRAMSHIFT_TRANSFER")
    {
        let cap = a["BudgetMiB"].parse::<u64>()?;
        if (256..=20480).contains(&cap) {
            return Ok(Some(cap + 2048));
        }
    }
    Ok(None)
}

impl Adaptive {
    fn policy(&mut self) -> Result<&mut policy::Policy> {
        if self.policy.is_none() {
            self.policy = Some(policy::Policy::new()?);
        }
        Ok(self.policy.as_mut().unwrap())
    }
    fn admit(
        &mut self,
        hw: &V,
        key: &str,
        incoming: u64,
        app: &App,
        study: Option<&concurrent::Study>,
    ) -> Result<bool> {
        let Some((live, first)) = self.peaks.get(key).cloned() else {
            ensure!(study.is_none(), "First worker has no shared budget.");
            return Ok(false);
        };
        let gate = if let Some(s) = study {
            let profile = concurrent::key(&first, &concurrent::identity(app), hw)?;
            s.gate(self.policy()?, &profile)?
        } else {
            "coexist".to_owned()
        };
        let total = hw["total"].as_u64().context("Missing capacity")?;
        let free = hw["free"].as_u64().context("Missing headroom")?;
        let initial = self.initial;
        Ok(self.policy()?.call(&format!(
            "{gate} {total} {initial} {free} {live} {incoming}"
        ))? == "ok")
    }
    fn sample(&mut self, all: &[String]) -> Result<()> {
        if !self.concurrent
            || self
                .sample
                .is_some_and(|t| t.elapsed() < Duration::from_millis(750))
        {
            return Ok(());
        }
        self.sample = Some(Instant::now());
        let hw = host::hardware()?;
        ensure!(
            inventory(&hw) == all,
            "Device changed during shared operation."
        );
        let free = hw["free"].as_u64().context("Missing headroom")?;
        let prev = self.pressure;
        self.pressure = self
            .policy()?
            .call(&format!("pressure {free} {prev}"))?
            .parse()?;
        if self.pressure >= 2 {
            self.concurrent = false;
        }
        Ok(())
    }
}

#[derive(Default)]
pub struct Router {
    all: Vec<String>,
    adaptive: Adaptive,
    lanes: BTreeMap<String, lanes::Member>,
    engines: BTreeMap<u64, Engine>,
    retry: BTreeMap<u64, Instant>,
}
impl Router {
    // A lane ID must never be interpreted as a physical GPU bitmask.
    fn physical(&self, slot: u64) -> u64 {
        if self.all.len() == 1 {
            1
        } else {
            slot
        }
    }
    fn conflicts(&self, mask: u64) -> Vec<u64> {
        self.engines
            .iter()
            .filter(|(k, e)| {
                **k != mask && self.physical(**k) & self.physical(mask) != 0 && e.occupied()
            })
            .map(|(k, _)| *k)
            .collect()
    }
    fn acquire(&mut self, mask: u64, req: Option<&Request>, state: &mut V) -> Result<()> {
        if self.adaptive.concurrent {
            // Each private engine has already been admitted by the joint
            // budget rule. An exclusive grant cannot admit this overlap.
            ensure!(
                self.all.len() == 1 && (self.engines.len() == 2 || !self.lanes.is_empty()),
                "Invalid shared admission."
            );
            return Ok(());
        }
        let conflicts = self.conflicts(mask);
        for k in &conflicts {
            self.engines.get_mut(k).unwrap().can_yield(req, state)?;
        }
        for k in conflicts {
            self.engines.get_mut(&k).unwrap().yield_group(req, state)?;
        }
        let occupied = self
            .engines
            .iter()
            .filter(|(k, e)| **k != mask && e.occupied())
            .fold(0, |m, (k, _)| m | self.physical(*k));
        let home = self.physical(mask);
        ensure!(home & occupied == 0, "GPU group is still busy.");
        self.engines
            .get_mut(&mask)
            .unwrap()
            .authorize(home, occupied)
    }
    fn sync(&mut self, state: &mut V) {
        self.engines.retain(|_, e| !e.empty());
        self.retry.retain(|mask, _| self.engines.contains_key(mask));
        self.lanes
            .retain(|key, m| self.engines.get(&m.slot).is_some_and(|e| e.contains(key)));
        if self.engines.len() < 2 {
            if let Some(engine) = self.engines.remove(&COMPANION) {
                self.engines.insert(1, engine);
                self.retry.clear();
            }
            self.adaptive.concurrent = false;
        }
        self.adaptive
            .peaks
            .retain(|key, _| self.engines.values().any(|e| e.contains(key)));
        state["adaptive"] = if self.adaptive.peaks.is_empty() {
            V::Null
        } else {
            let mode = if self.adaptive.concurrent {
                "concurrent"
            } else if self.draining() {
                "draining"
            } else {
                "exclusive"
            };
            json!({"mode": mode, "low_samples": self.adaptive.pressure})
        };
        if let Some((count, budget)) = self.lane_status() {
            state["adaptive"]["lanes"] = json!(count);
            state["adaptive"]["reserved_mib"] = json!(budget);
        }
        let owners: Vec<_> = self
            .engines
            .values()
            .filter_map(|e| e.owner.as_ref())
            .collect();
        state["owner"] = if owners.len() == 1 {
            json!(owners[0])
        } else {
            V::Null
        };
        state["owners"] = json!(owners);
        if self.engines.is_empty() {
            self.all.clear();
            self.adaptive = Adaptive::default();
        }
    }
    pub fn start(
        &mut self,
        a: &App,
        state: &mut V,
        study: Option<&concurrent::Study>,
    ) -> Result<V> {
        let hw = host::hardware()?;
        let all = inventory(&hw);
        ensure!(
            self.engines.is_empty() || self.all == all,
            "GPU inventory changed. Finish the existing session first."
        );
        self.all = all;
        #[allow(unused_mut)]
        let mut plan = Placement::plan(a, &self.all)?;
        let peak = admission(a, cfg!(windows), self.all.len())?;
        if self.engines.is_empty() {
            self.adaptive.initial = hw["free"].as_u64().context("Missing initial headroom")?;
        }
        let mut mask = plan.mask;
        let instances = state["instances"]
            .as_object()
            .unwrap()
            .values()
            .filter(|i| i["adapter"] != "standalone")
            .count();
        ensure!(instances < 32, "At most 32 shared apps.");
        let vars = catalog::env_vars(a, false)?;
        if let Some(spec) = vars.get(LANE) {
            ensure!(study.is_none(), "A pair study cannot admit a lane.");
            let result = self.start_lane(a, state, &hw, plan, spec);
            self.sync(state);
            return result;
        }
        ensure!(
            self.lanes.is_empty(),
            "Set a lane on every shared row or finish the lane session first."
        );
        let key = catalog::binding(a)?;
        let owner = self
            .engines
            .get(&1)
            .filter(|engine| instances == 1 && self.engines.len() == 1 && engine.occupied())
            .and_then(|engine| engine.owner.as_deref());
        if let (Some(incoming), Some(owner)) = (peak, owner) {
            if self.adaptive.admit(&hw, owner, incoming, a, study)? {
                mask = COMPANION;
            }
        } else {
            ensure!(
                study.is_none(),
                "Pair launch needs one resident peer and a bounded incoming app."
            );
        }
        #[cfg(windows)]
        for (k, e) in &self.engines {
            if *k != mask {
                let (cap, pins) = e.reserved();
                plan.reserved.0 += cap;
                plan.reserved.1 += pins;
            }
        }
        // The third launch returns to exclusive scheduling before it can start.
        self.adaptive.concurrent = mask == COMPANION;
        if self.adaptive.concurrent {
            self.adaptive.pressure = 0;
            self.adaptive.sample = None;
        }
        self.engines.entry(mask).or_default();
        let result = (|| {
            // A fresh launch never counts as an interruptible LLM request.
            #[cfg(unix)]
            self.acquire(mask, None, state)?;
            #[cfg(windows)]
            {
                let request = Request {
                    rank: a["Rank"].parse()?,
                    since: Instant::now(),
                };
                self.acquire(mask, Some(&request), state)?;
            }
            let engine = self.engines.get_mut(&mask).unwrap();
            if mask == COMPANION {
                engine.authorize_shared()?;
            }
            let mut v = engine.start(a, state, &plan)?;
            if let Some(peak) = peak {
                self.adaptive
                    .peaks
                    .insert(key, (peak, concurrent::identity(a)));
            }
            if study.is_some() {
                v["pair_mode"] = json!(if mask == COMPANION {
                    "concurrent"
                } else {
                    "priority"
                });
            }
            v["gpu_uuids"] = json!(plan.ids);
            v["admission_mib"] = json!(peak);
            Ok(v)
        })();
        self.sync(state);
        result
    }
    pub fn stop(&mut self, key: &str, state: &mut V) -> Result<()> {
        let engine = self
            .engines
            .values_mut()
            .find(|e| e.contains(key))
            .context("No matching worker.")?;
        let result = engine.stop(key, state);
        self.sync(state);
        result
    }
    fn step(&mut self, mask: u64, state: &mut V) -> Result<()> {
        if !self.adaptive.concurrent && !self.engines[&mask].occupied() {
            if self.conflicts(mask).is_empty() {
                self.acquire(mask, None, state)?;
            } else {
                if self.retry.get(&mask).is_some_and(|t| *t > Instant::now()) {
                    return Ok(());
                }
                let Some(req) = self.engines.get_mut(&mask).unwrap().interest(state)? else {
                    return Ok(());
                };
                self.retry
                    .insert(mask, Instant::now() + Duration::from_millis(100));
                self.acquire(mask, Some(&req), state)?;
            }
        }
        self.engines.get_mut(&mask).unwrap().tick(state)
    }
    fn draining(&self) -> bool {
        !self.adaptive.concurrent
            && self.all.len() == 1
            && self
                .engines
                .values()
                .filter(|e| e.occupied())
                .take(2)
                .count()
                == 2
    }
    pub fn tick(&mut self, state: &mut V) -> Result<()> {
        let mut failure = self.adaptive.sample(&self.all);
        if failure.is_err() {
            // A lost memory reading cannot authorize a new concurrent grant.
            self.adaptive.concurrent = false;
        }
        if self.draining() {
            // Keep draining even when earlier slots have already yielded.
            let mut slots: Vec<_> = self
                .engines
                .iter()
                .filter(|(_, e)| e.occupied())
                .map(|(id, _)| *id)
                .collect();
            slots.sort_by_key(|slot| {
                self.engines[slot]
                    .owner
                    .as_ref()
                    .and_then(|k| state["instances"][k]["rank"].as_u64())
                    .unwrap_or(4)
            });
            for slot in slots {
                let engine = self.engines.get_mut(&slot).unwrap();
                if engine.can_yield(None, state).is_ok() {
                    failure = engine.yield_group(None, state);
                    break;
                }
            }
        }
        for mask in self.engines.keys().copied().collect::<Vec<_>>() {
            if let Err(e) = self.step(mask, state) {
                failure = Err(e)
            }
        }
        self.sync(state);
        failure
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const A: &str = "GPU-12345678-0000-1111-2222-000000000001";
    const B: &str = "GPU-12345678-0000-1111-2222-000000000002";
    #[test]
    fn device_order_and_overlap() -> Result<()> {
        let a = format!("{A},Fast,1,24576,21123,5");
        let b = format!("{B},Slow,1,8192,999,1");
        let hw = host::parse_inventory(&format!("{b}\n{a}"))?;
        let all = inventory(&hw);
        assert_eq!(
            all,
            inventory(&host::parse_inventory(&format!("{a}\n{b}"))?)
        );
        let ids = visible(Some(&format!("{B},{A}")), None, &all)?;
        let plan = Placement {
            multi_host: true,
            mask: mask_of(&all, &ids)?,
            ids,
            #[cfg(windows)]
            reserved: (0, 0),
        };
        assert_eq!(plan.mask, 3);
        assert_eq!(plan.cards(&hw)?[0]["free"], 999);
        assert_eq!(plan.cards(&hw)?[1]["free"], 21123);
        assert_eq!(mask_of(&all, &[A.into()])? & mask_of(&all, &[B.into()])?, 0);
        assert!(plan.cards(&host::parse_inventory(&b)?).is_err());
        assert!(mask_of(&all, &[B.into(), B.into()]).is_err());
        assert!(host::parse_inventory(&format!("{a}\n{a}")).is_err());
        assert!(host::parse_inventory(&format!("{a}\ninvalid")).is_err());
        for bad in ["", "-1", "1,2", "0,", "GPU-123", "MIG-123", "1,0,1"] {
            assert!(visible(Some(bad), None, &all).is_err());
        }
        Ok(())
    }
}

#[test]
fn automatic_admission_requires_known_bounds_and_respects_exclusions() -> Result<()> {
    let mut a = catalog::normalize(serde_json::from_value(json!({"Id":"app","Name":"test",
        "Adapter":"llama","File":"app","Folder":"."}))?)?;
    assert_eq!(admission(&a, true, 1)?, None);
    a.insert("BudgetMiB".into(), "4096".into());
    assert_eq!(admission(&a, true, 1)?, Some(6144));
    assert_eq!(admission(&a, false, 1)?, None);
    assert_eq!(admission(&a, true, 2)?, None);
    a.insert("Adapter".into(), "cuda".into());
    assert_eq!(admission(&a, true, 1)?, None);
    a.insert("Variables".into(), "VRAMSHIFT_WORKING_SET_MIB=4096".into());
    assert_eq!(admission(&a, false, 1)?, Some(4096));
    a.insert("Exclusive".into(), "true".into());
    assert_eq!(admission(&a, true, 1)?, None);
    a.insert("Exclusive".into(), "false".into());
    assert!(!catalog::normalize(a.clone())?.contains_key("Exclusive"));
    a.insert("Exclusive".into(), "yes".into());
    assert!(catalog::normalize(a).is_err());
    Ok(())
}
