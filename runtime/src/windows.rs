//! One Lean lease per physical GPU group, many rows of any priority.
use super::*;
use catalog::App;
use policy::Policy;
use protocol::Report;
use server::Server;
use std::{
    collections::BTreeMap,
    sync::{mpsc::TryRecvError, Arc},
    thread::{self, sleep},
};

#[derive(Debug)]
struct Capacity;
impl std::fmt::Display for Capacity {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Insufficient GPU memory, host commit or pinned RAM.")
    }
}
impl std::error::Error for Capacity {}
struct Worker {
    process: spawn::Process,
    server: Option<Arc<Server>>,
    rank: u8,
    cap: u64,
    pins: u64,
    host_limit: u64,
    host_used: u64,
    pending: Option<Instant>,
    retry: Option<Instant>,
    ready: bool,
    snapshot: Option<(u64, u64, u64)>,
    report: Report,
    epoch: u64,
    adaptive: bool,
    // Only optional backing, excluding allocations with live client handles.
    kept: u64,
    last_kept: u64,
    preparing: bool,
    repaired: bool,
    staged: u64,
    overlap: bool,
    stream: bool,
    windows: std::collections::VecDeque<u64>,
    backing: bool,
    backed: u64,
    preload_limit: Option<u64>,
    prefix: u64,
    spill_start: Option<Instant>,
    reused: u64,
}
impl Worker {
    fn notice(&mut self, line: &str) -> Result<()> {
        match line {
            "ready" if !self.ready => self.ready = true,
            "need" if self.ready => {
                self.pending.get_or_insert_with(Instant::now);
            }
            _ if line.starts_with("loaded ") => {
                let limit = self.windows.pop_front().context("Unsolicited preload.")?;
                self.prefix = protocol::window_reply(line, "loaded", self.epoch, limit)?;
            }
            _ if self.preload_limit.is_some() && line.starts_with("preloaded ") => {
                self.prefix = protocol::prefix_reply(
                    line,
                    "preloaded",
                    self.epoch,
                    self.preload_limit.take().unwrap(),
                )?;
            }
            _ if self.preparing && line.starts_with("prepared ") => {
                let fields = line.split_ascii_whitespace().collect::<Vec<_>>();
                ensure!(
                    fields.len() == 3 && fields[1].parse::<u64>()? == self.epoch,
                    "Stale preparation."
                );
                let bytes = fields[2].parse::<u64>()?;
                ensure!(
                    bytes <= (16 << 20) && bytes <= self.snapshot.unwrap_or_default().1,
                    "Invalid staging size."
                );
                self.staged += bytes;
                self.preparing = false;
            }
            _ => bail!("Invalid event or CUDA worker fault."),
        }
        Ok(())
    }
    fn spill(&mut self, limit: u64, window: bool) -> Result<u64> {
        let start = *self.spill_start.get_or_insert_with(Instant::now);
        if window {
            writeln!(self.process.send, "window {} {}", self.epoch, limit >> 20)?;
        } else {
            writeln!(self.process.send, "spill {}", self.epoch)?;
        }
        loop {
            let timeout = Duration::from_secs(180)
                .checked_sub(start.elapsed())
                .context("Spill timeout.")?;
            let line = self
                .process
                .events
                .recv_timeout(timeout)
                .context("Spill disconnected.")?;
            if window && line.starts_with("windowed ") {
                return protocol::window_reply(&line, "windowed", self.epoch, limit >> 20);
            }
            if !window && line.starts_with("spilled ") {
                return protocol::prefix_reply(&line, "spilled", self.epoch, limit);
            }
            self.notice(&line)?;
        }
    }
    fn exchange(
        &mut self,
        action: &str,
        expected: &str,
        epoch: u64,
        keep: Option<u64>,
    ) -> Result<(String, Report)> {
        let start = Instant::now();
        if let Some(mib) = keep {
            writeln!(self.process.send, "{action} {epoch} {mib}")?;
        } else {
            writeln!(self.process.send, "{action} {epoch}")?;
        }
        loop {
            let timeout = Duration::from_secs(180)
                .checked_sub(start.elapsed())
                .context("Gate timed out.")?;
            let line = self
                .process
                .events
                .recv_timeout(timeout)
                .context("Gate timed out or disconnected.")?;
            let kind = line.split_ascii_whitespace().next().unwrap_or("");
            if action == "restore" && kind == "repaired" {
                ensure!(
                    !self.repaired && line.trim_end() == format!("repaired {epoch}"),
                    "Stale repair notice."
                );
                self.repaired = true;
                continue;
            }
            if kind == expected
                || matches!(
                    (action, kind),
                    ("restore", "pressure" | "backing")
                        | ("pause", "busy" | "blocked")
                        | ("status", "blocked")
                )
            {
                ensure!(
                    !self.preparing && self.preload_limit.is_none() && self.windows.is_empty(),
                    "Missing preparation acknowledgement."
                );
                let r = Report::parse(&line, kind, epoch, self.cap << 20)?;
                ensure!(
                    r.host <= self.host_limit << 20,
                    "Host extension exceeded its budget."
                );
                if matches!(kind, "drained" | "status") {
                    self.host_used = r.host;
                }
                self.report = r;
                return Ok((kind.into(), r));
            }
            self.notice(&line)?;
        }
    }
    fn poll(&mut self) -> Result<()> {
        ensure!(self.process.alive(), "App exited.");
        for _ in 0..128 {
            match self.process.events.try_recv() {
                Ok(line) => self.notice(&line)?,
                Err(TryRecvError::Empty) => break,
                Err(_) => bail!("CUDA gate disconnected."),
            }
        }
        Ok(())
    }
}

#[derive(Default)]
pub struct Engine {
    workers: BTreeMap<String, Worker>,
    policy: Option<Policy>,
    pub(super) owner: Option<String>,
    multi: bool,
    pub(super) partitioned: bool,
    since: Option<Instant>,
    last: Option<Instant>,
    phase: &'static str,
    restores: u64,
    compared: u64,
    max_wait: u128,
    retries: u64,
}
impl Engine {
    fn policy(&mut self) -> &mut Policy {
        self.policy.as_mut().unwrap()
    }
    fn command(&mut self, action: &str, expected: &str, state: &mut V) -> Result<(String, Report)> {
        let key = self.owner.as_ref().context("Missing owner.")?;
        let w = self.workers.get_mut(key).context("Missing worker.")?;
        let policy = self.policy.as_mut().unwrap();
        policy.permit(action, w.rank)?;
        let epoch = policy.epoch;
        let start = w.spill_start.take().unwrap_or_else(Instant::now);
        let (kind, r) = w.exchange(action, expected, epoch, None)?;
        let kind = kind.as_str();
        if kind == "copied" {
            w.reused += r.layout.1 - r.moved - r.filled;
        }
        if matches!(kind, "copied" | "restored") && r.layout.1 > 0 {
            let ms = start.elapsed().as_millis().max(1);
            let id = state["instances"][key]["row"].clone();
            let mut ev = json!({"row":id,"job":key,"epoch":epoch,"kind":kind,"ms":ms,
                "mib":r.moved>>20,"bytes":r.moved,"logical_bytes":r.layout.1,"fill_bytes":r.filled});
            if w.backing {
                ev["file_bytes"] = json!(r.disk);
                w.backed = r.disk;
            }
            if kind == "copied" {
                ev["compared_bytes"] = json!(r.compared);
                ev["unchanged_bytes"] = json!(r.unchanged);
                ev["zero_bytes"] = json!(r.zeros);
                ev["delta_bytes"] = json!(r.delta);
            } else {
                ensure!(r.early <= w.prefix, "Unconfirmed preload.");
                ev["preloaded_bytes"] = json!(r.early);
                ev["gpu_checked_bytes"] = json!(r.checked);
                ev["readback_bytes"] = json!(r.layout.1 - r.checked - r.remote);
                if r.remote != 0 {
                    ev["remote_bytes"] = json!(r.remote);
                }
            }
            session::record_transfer(state, ev);
        }
        Ok((kind.into(), r))
    }
    fn ack(&mut self, event: &str) -> Result<()> {
        let rank = self.workers[self.owner.as_ref().unwrap()].rank;
        self.policy().ack(event, rank)
    }
    fn park(&mut self, state: &mut V, target: Option<&str>) -> Result<bool> {
        let (kind, drained) = self.command("pause", "drained", state)?;
        if kind != "drained" {
            recovery::worker(state, self.owner.as_ref().unwrap(), "safe_point", "waiting");
            self.phase = "Waiting for safe point";
            return Ok(false);
        }
        self.ack("pause")?;
        self.ack("drained")?;
        let key = self.owner.clone().unwrap();
        let mut layout = drained.layout;
        self.workers.get_mut(&key).unwrap().adaptive = drained.room.is_some();
        // Only a peer on the very same physical card can spend retained or
        // preloaded bytes. A group release must free all optional backing.
        if let Some(target) = target.filter(|_| !self.multi && !self.partitioned) {
            if self.workers.len() == 2 && self.workers.values().all(|w| w.retry.is_none()) {
                // Charge the peer only for its missing allocation budget. A retained
                // span is acknowledged by both layouts and stays mapped until grant.
                let peer = &self.workers[target];
                let peak = peer.cap;
                let kept = peer.kept >> 20;
                let mut reserve = peak;
                if kept > 0 && (256..=20480).contains(&peak) && peer.snapshot.is_some() {
                    reserve = self
                        .policy()
                        .call(&format!("reserve {peak} {kept}"))?
                        .parse()?;
                    ensure!(
                        reserve <= peak && reserve + kept >= peak,
                        "Invalid resident credit."
                    );
                }
                if let Some((free, movable, need)) = protocol::retention_plan(drained, reserve) {
                    let limit = self
                        .policy()
                        .call(&format!("retain {free} {movable} {need}"))?
                        .parse::<u64>()?;
                    ensure!(
                        limit <= movable.min(free + movable - need),
                        "Invalid retention budget."
                    );
                    if limit > 0 {
                        let rank = self.workers[&key].rank;
                        self.policy().permit("keep", rank)?;
                        let w = self.workers.get_mut(&key).unwrap();
                        let (_, kept) = w.exchange("keep", "kept", w.epoch, Some(limit))?;
                        w.kept = protocol::retained_span(drained, kept, limit)?;
                        layout = kept.layout;
                    }
                }
            }
            // A partial spill releases physical space, never a lease. Bind
            // the upload budget to the exact parked peer and its old epoch.
            let peer_layout = self.workers[target].snapshot.unwrap_or_default();
            let mut preload = 0;
            if self.workers[&key].overlap
                && self.workers[target].overlap
                && !self.workers[target].backing
                && self.workers[target].retry.is_none()
                && (self.workers.len() == 2 || self.workers.values().all(|w| w.kept == 0))
                && layout.0 > 1
                && layout.2 >= 128 << 20
                && peer_layout.2 >= 64 << 20
            {
                let rank = self.workers[&key].rank;
                self.policy().permit("spill", rank)?;
                let rolling = self.workers[&key].stream
                    && self.workers[target].stream
                    && layout.2 >= 1024 << 20;
                let mut limit = if rolling { 512 << 20 } else { layout.2 / 2 };
                let mut prior = 0;
                let mut issued = 0;
                loop {
                    let released = self.workers.get_mut(&key).unwrap().spill(limit, rolling)?;
                    ensure!(
                        released >= prior && released <= layout.2,
                        "Invalid release credit."
                    );
                    prior = released;
                    let budget = self
                        .policy()
                        .call(&format!("preload {released} {}", peer_layout.2))?
                        .parse::<u64>()?;
                    ensure!(
                        budget <= released.min(peer_layout.2),
                        "Invalid preload budget."
                    );
                    let mib = budget >> 20;
                    if !rolling {
                        preload = mib;
                        break;
                    }
                    if mib > issued {
                        let peer = self.workers.get_mut(target).unwrap();
                        peer.windows.push_back(mib);
                        // The FIFO can hold the entire bounded sequence (at most 40 messages).
                        // A departing peer cannot invalidate an in-progress snapshot.
                        if writeln!(peer.process.send, "loadto {} {mib}", peer.epoch).is_err() {
                            break;
                        }
                        issued = mib;
                    }
                    if limit + (512 << 20) >= layout.2 || issued >= peer_layout.2 >> 20 {
                        break;
                    }
                    limit += 512 << 20;
                }
            }
            // The next worker prepares host buffers in parallel with our save.
            // Its reply precedes its restore reply on the same FIFO. A dead peer
            // must not terminate the current owner during a successful save.
            let peer = self.workers.get_mut(target).unwrap();
            if preload > 0 {
                peer.preload_limit = Some(preload << 20);
                let _ = writeln!(peer.process.send, "preload {} {preload}", peer.epoch);
            } else if !peer.backing
                && peer.windows.is_empty()
                && layout.1 > 0
                && peer.adaptive
                && peer.retry.is_none()
                && !peer.preparing
                && peer.snapshot.is_some_and(|s| s.1 >= 16 << 20)
            {
                peer.preparing = writeln!(peer.process.send, "prepare {}", peer.epoch).is_ok();
            }
        }
        ensure!(
            self.command("copy", "copied", state)?.1.layout == layout,
            "Layout changed during save."
        );
        self.ack("copied")?;
        ensure!(
            self.command("unmap", "parked", state)?.1.layout == layout,
            "Layout changed during unmap."
        );
        self.ack("parked")?;
        let key = self.owner.take().unwrap();
        recovery::cleared(state, &key, "parked");
        self.workers.get_mut(&key).unwrap().snapshot = Some(layout);
        Ok(true)
    }
    // Reclaim only optional backing, with every application gate closed.
    // Never let a stale reply from a parked worker retire a healthy owner.
    fn trim(&mut self, state: &mut V) -> Result<()> {
        ensure!(self.owner.is_none(), "Cannot trim during an active lease.");
        let parked = self
            .workers
            .iter()
            .filter(|(_, w)| {
                w.kept > 0 || w.preload_limit.is_some() || !w.windows.is_empty() || w.prefix > 0
            })
            .map(|(k, _)| k.clone())
            .collect::<Vec<_>>();
        for key in parked {
            let epoch = self.workers[&key].epoch;
            ensure!(
                self.policy().call(&format!("trim {epoch}"))? == "ok",
                "Trim refused."
            );
            let w = self.workers.get_mut(&key).unwrap();
            let result = (|| -> Result<()> {
                let old = w.report;
                if w.preload_limit.is_some() || !w.windows.is_empty() || w.prefix > 0 {
                    let (_, dropped) = w.exchange("discard", "discarded", epoch, None)?;
                    ensure!(
                        dropped.layout == old.layout,
                        "Layout changed on preload discard."
                    );
                    w.prefix = 0;
                }
                if w.kept == 0 {
                    return Ok(());
                }
                let (_, full) = w.exchange("trim", "trimmed", epoch, None)?;
                ensure!(
                    protocol::retained_span(full, old, w.cap)? == w.kept,
                    "Incomplete trim."
                );
                w.snapshot = Some(full.layout);
                w.kept = 0;
                Ok(())
            })();
            if let Err(e) = result {
                recovery::worker(state, &key, "worker_exited", "intervention");
                self.retire(&key, state)?;
                state["warning"] = json!(format!("{key} · {e}"));
            }
        }
        Ok(())
    }
    fn grant(&mut self, key: &str, state: &mut V) -> Result<()> {
        let w = &self.workers[key];
        let rank = w.rank;
        let layout = w.snapshot.unwrap_or_default();
        self.policy().claim(rank)?;
        self.owner = Some(key.into());
        let (kind, r) = self.command("restore", "restored", state)?;
        self.workers.get_mut(key).unwrap().prefix = 0;
        // Any queued preparation acknowledgement carries the parked epoch.
        self.workers.get_mut(key).unwrap().epoch = self.policy.as_ref().unwrap().epoch;
        ensure!(r.layout == layout, "Layout changed during restore.");
        if matches!(kind.as_str(), "pressure" | "backing") {
            ensure!(layout.0 > 0, "Invalid pressure report.");
            self.ack("rollback")?;
            self.workers.get_mut(key).unwrap().retry =
                Some(Instant::now() + Duration::from_secs(3));
            recovery::worker(
                state,
                key,
                if kind == "backing" {
                    "backing_unavailable"
                } else {
                    "memory_pressure"
                },
                "waiting",
            );
            self.retries += 1;
            self.owner = None;
            self.trim(state)?;
            return Ok(());
        }
        self.ack("restored")?;
        ensure!(
            self.command("open", "opened", state)?.1.layout == layout,
            "Layout changed before open."
        );
        self.policy().opened(rank)?;
        if layout.0 > 0 {
            self.restores += 1;
            self.compared += layout.1
        }
        let w = self.workers.get_mut(key).unwrap();
        if let Some(ts) = w.pending.take() {
            self.max_wait = self.max_wait.max(ts.elapsed().as_millis());
        }
        if std::mem::take(&mut w.repaired) {
            recovery::worker(state, key, "verification_repaired", "recovered");
        } else {
            recovery::cleared(state, key, "resumed");
        }
        w.retry = None;
        w.last_kept = w.kept;
        w.kept = 0;
        self.since = Some(Instant::now());
        self.phase = "Resident";
        Ok(())
    }
    fn schedule(&mut self, state: &mut V) -> Result<()> {
        let mut waiting = self
            .workers
            .iter()
            .filter_map(|(k, w)| {
                if self.owner.as_ref() == Some(k) || w.retry.is_some_and(|t| t > Instant::now()) {
                    return None;
                }
                w.pending.map(|since| (k.clone(), w.rank, since))
            })
            .collect::<Vec<_>>();
        if waiting.is_empty()
            && self
                .last
                .is_some_and(|t| t.elapsed() < Duration::from_secs(1))
        {
            return Ok(());
        }
        self.last = Some(Instant::now());
        if waiting.is_empty() {
            // A parked worker can still encounter pressure after a handoff.
            // Never confuse a failed host probe with a fault in the GPU owner.
            let keys = self
                .workers
                .iter()
                .filter(|(k, w)| {
                    w.backing
                        && w.retry.is_none()
                        && self.owner.as_ref() != Some(k)
                        && w.snapshot.is_some_and(|s| s.1 >= 2 << 20)
                })
                .map(|(k, _)| k.clone())
                .collect::<Vec<_>>();
            for key in keys {
                let w = self.workers.get_mut(&key).unwrap();
                match w.exchange("back", "backed", w.epoch, None) {
                    Ok((_, r)) if Some(r.layout) == w.snapshot => w.backed = r.disk,
                    _ => {
                        recovery::worker(state, &key, "transfer_failed", "intervention");
                        self.retire(&key, state)?;
                        state["warning"] = json!("Parked worker lost during memory check.");
                    }
                }
            }
        }
        let (rank, age) = if let Some(key) = &self.owner {
            let rank = self.workers[key].rank;
            let (kind, status) = self.command("status", "status", state)?;
            if kind == "blocked" {
                recovery::worker(
                    state,
                    self.owner.as_ref().unwrap(),
                    "unsupported_path",
                    "waiting",
                );
                self.phase = "Unsupported CUDA path";
                return Ok(());
            }
            self.phase = "Resident";
            (rank, status.idle)
        } else {
            (0, 0)
        };
        waiting.sort_by_key(|row| row.2);
        let requests = waiting.iter().map(|v| (v.1, v.2)).collect::<Vec<_>>();
        let elapsed = self.since.map_or(0, |t| t.elapsed().as_millis());
        if let Some(i) = self.policy().pick(rank, elapsed, age, &requests)? {
            let cold = self.owner.is_none();
            if !cold && !self.park(state, Some(&waiting[i].0))? {
                return Ok(());
            }
            if cold || (self.workers.len() > 2 && self.workers.values().any(|w| w.kept > 0)) {
                self.trim(state)?;
            }
            if self.workers.contains_key(&waiting[i].0) {
                self.grant(&waiting[i].0, state)?;
            }
        }
        Ok(())
    }
    fn update(&self, state: &mut V) {
        state["owner"] = json!(self.owner);
        for (key, w) in &self.workers {
            let i = &mut state["instances"][key];
            let resident = self.owner.as_ref() == Some(key);
            let r = w.report;
            i["gpu"] = json!(if resident {
                self.phase
            } else if w.retry.is_some() {
                "Memory pressure"
            } else if w.pending.is_some() {
                "Waiting"
            } else if w.snapshot.is_some() {
                "Parked"
            } else {
                "Idle"
            });
            i["file_backed_bytes"] = json!(if resident { 0 } else { w.backed });
            i["last_kept_bytes"] = json!(w.last_kept);
            i["kept_bytes"] = json!(w.kept);
            i["prepared_bytes"] = json!(w.staged);
            i["reused_bytes"] = json!(w.reused);
            i["budget"] = json!(w.cap);
            i["tracked"] = json!(r.tracked >> 20);
            i["pinned"] = json!((r.pinned + w.host_used) >> 20);
            if w.host_limit > 0 {
                i["host_budget_mib"] = json!(w.host_limit);
                i["host_used_bytes"] = json!(w.host_used);
            }
            i["snapshot"] = json!(if resident {
                0
            } else {
                w.snapshot.unwrap_or_default().1 >> 20
            });
            i["retained"] = json!(r.tracked.saturating_sub(r.layout.2) >> 20);
            i["mib"] = json!(r.layout.1 >> 20);
            i["age"] = json!(w.pending.map_or(0, |t| t.elapsed().as_secs()));
        }
        if let Some(p) = &self.policy {
            state["controller"] = json!(p.pid());
            state["telemetry"] = json!({"epoch":p.epoch,"retries":self.retries,"restored":self.compared,"restarts":p.restarts,"max_wait_ms":self.max_wait});
        }
    }
    pub fn contains(&self, key: &str) -> bool {
        self.workers.contains_key(key)
    }
    pub fn occupied(&self) -> bool {
        self.owner.is_some()
    }
    pub fn empty(&self) -> bool {
        self.workers.is_empty()
    }
    pub fn reserved(&self) -> (u64, u64) {
        self.workers.values().fold((0, 0), |(cap, pins), w| {
            (
                cap + w.cap + w.host_limit + 32,
                pins + w.pins + w.host_limit + 32,
            )
        })
    }
    // The router already received the joint admission grant from Lean.
    pub fn authorize_shared(&mut self) -> Result<()> {
        ensure!(self.empty(), "Shared lease needs a fresh worker.");
        self.policy = Some(Policy::new()?);
        Ok(())
    }
    pub fn authorize(&mut self, mask: u64, occupied: u64) -> Result<()> {
        if self.policy.is_none() {
            self.policy = Some(Policy::new()?);
        }
        self.multi = mask.count_ones() > 1;
        self.policy().authorize(mask, occupied)
    }
    pub fn interest(&mut self, state: &mut V) -> Result<Option<groups::Request>> {
        self.poll(state)?;
        self.update(state);
        let mut q = self
            .workers
            .values()
            .filter(|w| w.retry.is_none_or(|t| t <= Instant::now()))
            .filter_map(|w| w.pending.map(|t| (w.rank, t)))
            .collect::<Vec<_>>();
        q.sort_by_key(|v| v.1);
        Ok(self.policy().pick(0, 0, 0, &q)?.map(|i| groups::Request {
            rank: q[i].0,
            since: q[i].1,
        }))
    }
    pub fn can_yield(&mut self, req: Option<&groups::Request>, state: &mut V) -> Result<()> {
        let rank = self.workers[self.owner.as_ref().unwrap()].rank;
        let (kind, r) = self.command("status", "status", state)?;
        ensure!(
            kind != "blocked",
            "Current app uses an unsupported CUDA path."
        );
        if let Some(q) = req {
            let elapsed = self.since.unwrap().elapsed().as_millis();
            ensure!(
                self.policy()
                    .pick(rank, elapsed, r.idle, &[(q.rank, q.since)])?
                    .is_some(),
                "Waiting for GPU group."
            );
        }
        Ok(())
    }
    pub fn yield_group(&mut self, _: Option<&groups::Request>, state: &mut V) -> Result<()> {
        ensure!(self.park(state, None)?, "Waiting for safe point.");
        self.trim(state)?;
        self.update(state);
        Ok(())
    }
    fn poll(&mut self, state: &mut V) -> Result<()> {
        for key in self.workers.keys().cloned().collect::<Vec<_>>() {
            if let Err(e) = self.workers.get_mut(&key).unwrap().poll() {
                recovery::worker(state, &key, "worker_exited", "intervention");
                self.retire(&key, state)?;
                state["warning"] = json!(format!("{key} · {e}"));
            }
        }
        Ok(())
    }
    pub fn tick(&mut self, state: &mut V) -> Result<()> {
        if self.workers.is_empty() {
            return Ok(());
        }
        self.poll(state)?;
        if let Err(e) = self.schedule(state) {
            // An interrupted transition is never retried against an unknown
            // mapping. Confirm this instance's exit before granting a sibling.
            if let Some(key) = self.owner.clone() {
                recovery::worker(state, &key, "transfer_failed", "intervention");
                self.retire(&key, state)?
            }
            return Err(e);
        }
        self.update(state);
        Ok(())
    }
    fn reserve(
        &mut self,
        a: &App,
        state: &mut V,
        plan: &groups::Placement,
    ) -> Result<(Vec<u64>, u64)> {
        ensure!(self.workers.len() < 32, "At most 32 shared apps.");
        let reclaim = if self.owner.is_some() {
            let (kind, r) = self.command("status", "status", state)?;
            ensure!(
                kind != "blocked",
                "Current app uses an unsupported CUDA path."
            );
            (r.layout.2 - r.remote) >> 20
        } else {
            0
        };
        let m = host::device()?;
        let count = |k: &str| m[k].as_u64().unwrap();
        let ram = count("physical");
        let (local, locked) = self.reserved();
        let commit = count("commit").saturating_sub(local + plan.reserved.0 + 2048);
        let available = count("ram")
            .saturating_sub(2048)
            .min(ram / 4)
            .saturating_sub(locked + plan.reserved.1);
        let requested = a["BudgetMiB"].parse::<u64>()?;
        let mut limits = vec![];
        for card in plan.cards(&m)? {
            let total = card["total"].as_u64().unwrap();
            let credit = if self.multi {
                0
            } else {
                reclaim + (self.workers.values().map(|w| w.kept).sum::<u64>() >> 20)
            };
            let room = total
                .min(card["free"].as_u64().unwrap() + credit)
                .saturating_sub(512 + 512.max(total / 32));
            let limit = if requested == 0 {
                room.min(20480)
            } else {
                requested
            };
            if !(256..=20480).contains(&limit)
                || self
                    .policy()
                    .call(&format!("budget {room} 0 0 {limit} 0 0"))?
                    != "0"
            {
                return Err(Capacity.into());
            }
            limits.push(limit);
        }
        let cap: u64 = limits.iter().sum();
        let vars = catalog::env_vars(a, true)?;
        let remote = vars
            .get("VRAMSHIFT_TRANSFER")
            .is_some_and(|s| s == "remote");
        ensure!(
            !remote || limits.len() == 1,
            "Remote placement requires one GPU."
        );
        let host_limit = vars
            .get("VRAMSHIFT_HOST_MIB")
            .map(|s| s.parse::<u64>())
            .transpose()?
            .unwrap_or(0);
        let pins = match vars.get("NVSB_PINNED_MIB").map(String::as_str).unwrap_or(
            if remote || a["AutoPin"] == "true" {
                "auto"
            } else {
                "0"
            },
        ) {
            "auto" => cap
                .min(if remote { 256 } else { cap })
                .min((ram / 8).saturating_sub(32))
                .min(available.saturating_sub(host_limit + 64)),
            s => s.parse()?,
        };
        ensure!(
            pins <= cap,
            "Insufficient CUDA budget or excessive pin limit."
        );
        let answer = self.policy().call(&format!(
            "budget {cap} {commit} {available} {cap} {} {}",
            cap + host_limit + 32,
            pins + host_limit + 32
        ))?;
        if answer != "0" {
            return Err(Capacity.into());
        }
        Ok((limits, pins))
    }
    fn await_ready(&mut self, key: &str, state: &mut V) -> Result<()> {
        let server = self.workers[key].server.clone();
        let mut task = server.map(|s| thread::spawn(move || s.ready()));
        let start = Instant::now();
        loop {
            self.tick(state)?;
            let w = self
                .workers
                .get(key)
                .context("App disconnected during startup. Check its log.")?;
            if task.as_ref().is_some_and(|t| t.is_finished()) {
                task.take()
                    .unwrap()
                    .join()
                    .map_err(|_| anyhow::anyhow!("Service probe failed."))??;
            }
            if task.is_none()
                && w.ready
                && (w.server.as_ref().is_some_and(|s| s.mode == "comfy") || w.report.layout.0 > 0)
            {
                return Ok(());
            }
            ensure!(
                start.elapsed().as_secs() < if w.server.is_some() { 600 } else { 90 },
                "No supported CUDA activity. Check the launch command."
            );
            sleep(Duration::from_millis(10));
        }
    }
    pub fn start(&mut self, a: &App, state: &mut V, plan: &groups::Placement) -> Result<V> {
        if self.multi && self.owner.is_some() {
            let request = groups::Request {
                rank: a["Rank"].parse()?,
                since: Instant::now(),
            };
            self.can_yield(Some(&request), state)?;
            self.yield_group(Some(&request), state)?;
        }
        let key = catalog::binding(a)?;
        let start = Instant::now();
        let (limits, pins) = loop {
            match self.reserve(a, state, plan) {
                Ok(b) => break b,
                Err(e) if e.is::<Capacity>() && start.elapsed() < Duration::from_secs(8) => {
                    self.tick(state)?;
                    sleep(Duration::from_millis(150));
                }
                Err(e) => return Err(e),
            }
        };
        let settings = catalog::env_vars(a, false)?;
        let flags = settings
            .get("VRAMSHIFT_TRANSFER")
            .map(|s| catalog::transfer_flags(s))
            .transpose()?
            .unwrap_or(0);
        let cap = limits.iter().sum();
        let process = spawn::launch(a, plan, &limits, pins)?;
        let server = if a["Adapter"] == "cuda" {
            None
        } else {
            Some(Arc::new(Server::new(a, process.pid)?))
        };
        state["instances"][&key] = session::info(a, process.pid)?;
        state["instances"][&key]["guardian_pid"] = json!(process.guard.as_ref().map(|g| g.0.id()));
        self.workers.insert(
            key.clone(),
            Worker {
                process,
                server,
                cap,
                pins,
                host_used: 0,
                host_limit: settings
                    .get("VRAMSHIFT_HOST_MIB")
                    .map(|s| s.parse::<u64>())
                    .transpose()?
                    .unwrap_or(0),
                rank: a["Rank"].parse()?,
                pending: None,
                retry: None,
                ready: false,
                snapshot: None,
                report: Report::default(),
                epoch: 0,
                adaptive: false,
                kept: 0,
                last_kept: 0,
                preparing: false,
                repaired: false,
                staged: 0,
                overlap: !self.multi && flags & 32 != 0,
                stream: flags & 64 != 0,
                windows: Default::default(),
                backing: settings.contains_key("VRAMSHIFT_BACKING_FILE"),
                backed: 0,
                preload_limit: None,
                prefix: 0,
                spill_start: None,
                reused: 0,
            },
        );
        if let Err(e) = self.await_ready(&key, state) {
            if self.workers.contains_key(&key) {
                self.retire(&key, state)?;
            }
            return Err(e);
        }
        let port = catalog::port(a)?;
        if a["Adapter"] == "cuda"
            && port > 0
            && !host::owns(
                self.workers[&key].process.pid,
                port,
                std::net::Ipv4Addr::LOCALHOST,
            )
            .unwrap_or(false)
        {
            self.retire(&key, state)?;
            bail!("The configured port does not belong to this process.");
        }
        Ok(state["instances"][&key].clone())
    }
    fn retire(&mut self, key: &str, state: &mut V) -> Result<()> {
        let w = self.workers.get(key).context("Worker already stopped.")?;
        w.process.close()?;
        if self.owner.as_deref() == Some(key) {
            self.ack("departed")?;
            self.owner = None;
        }
        self.workers.remove(key);
        state["instances"].as_object_mut().unwrap().remove(key);
        self.update(state);
        Ok(())
    }
    pub fn stop(&mut self, key: &str, state: &mut V) -> Result<()> {
        if let Some(server) = self.workers[key].server.clone() {
            let task = thread::spawn(move || server.idle());
            while !task.is_finished() {
                if self.owner.is_some() {
                    self.tick(state)?;
                }
                sleep(Duration::from_millis(10));
            }
            ensure!(
                task.join()
                    .map_err(|_| anyhow::anyhow!("Idle probe failed."))??,
                "App is busy. Wait for its work to finish."
            );
        }
        self.retire(key, state)
    }
    fn marker(&mut self, state: &mut V, key: &str, path: PathBuf) -> Result<()> {
        let start = Instant::now();
        while !path.is_file() {
            self.tick(state)?;
            ensure!(
                self.workers.contains_key(key) && start.elapsed().as_secs() < 60,
                "CUDA worker timed out or exited."
            );
            sleep(Duration::from_millis(10));
        }
        ensure!(
            self.owner.as_deref() == Some(key),
            "CUDA call bypassed the active lease."
        );
        Ok(())
    }
}
pub fn test(
    rounds: u32,
    duration: u64,
    report: Option<&Path>,
    mut progress: Option<&mut dyn FnMut(u8) -> Result<()>>,
) -> Result<V> {
    let mut progress_log = if duration > 0 {
        Some(fs::File::create_new(
            report.unwrap().with_extension("progress.jsonl"),
        )?)
    } else {
        None
    };
    let dir = tempfile::tempdir()?;
    let mut e = Engine::default();
    let mut state = json!({"instances":{},"transfers":[]});
    // Keep the two-worker paced test comparable to historical reports.
    let jobs: &[(&str, &str)] = if progress.is_some() {
        &[("1", "video"), ("2", "image"), ("3", "llm")]
    } else {
        &[("3", "llm"), ("2", "image")]
    };
    let mut devices = 0;
    for &(rank, key) in jobs {
        let folder = dir.path().join(key);
        fs::create_dir(&folder)?;
        let a = catalog::normalize(serde_json::from_value(
            json!({"Name":key,"Id":key,"Rank":rank,"File":env::current_exe()?,"Folder":folder,"BudgetMiB":"256","Arguments":format!("--worker {rounds} \"{}\"",folder.display())}),
        )?)?;
        // The diagnostic workers are already at an explicit idle marker.
        if e.multi && e.owner.is_some() {
            e.yield_group(None, &mut state)?;
        }
        let plan = groups::Placement::plan(&a, &groups::inventory(&host::hardware()?))?;
        devices = plan.ids.len();
        e.authorize(plan.mask, 0)?;
        e.start(&a, &mut state, &plan)?;
        e.marker(&mut state, key, folder.join("ready"))?;
    }
    let start = Instant::now();
    if let Some(step) = &mut progress {
        step(3)?;
    }
    let mut samples = vec![];
    for index in 0..rounds {
        if duration > 0 {
            let target = duration as f64 * index as f64 / (rounds - 1) as f64;
            let mut prev = Instant::now();
            loop {
                ensure!(
                    !report.unwrap().with_extension("stop").exists(),
                    "Stopped by user."
                );
                let left = target - start.elapsed().as_secs_f64();
                ensure!(
                    left >= -10. && prev.elapsed().as_secs() < 10,
                    "Missed test interval."
                );
                if left <= 0. {
                    break;
                }
                prev = Instant::now();
                sleep(Duration::from_secs_f64(left.min(1.)));
            }
        }
        for &(_, key) in jobs {
            let path = dir.path().join(key).join(index.to_string());
            fs::File::create_new(&path)?;
            e.marker(&mut state, key, path.with_extension("pass"))?;
        }
        if index == 0 {
            if let Some(step) = &mut progress {
                step(4)?;
            }
        }
        if duration > 0 || [0, 1, rounds / 2, rounds - 1].contains(&index) || index % 50 == 0 {
            let (mut handles, mut rss) = spawn::current_sample()?;
            for w in e.workers.values() {
                let (h, r) = w.process.sample()?;
                handles += h;
                rss += r;
            }
            let sample = json!({"round":index,"handles":handles,"rss":rss,"elapsed_s":start.elapsed().as_secs_f64(),"restores":e.restores,"bytes":e.compared,"retries":e.retries,"switches":e.policy.as_ref().unwrap().epoch-1});
            if let Some(log) = &mut progress_log {
                writeln!(log, "{sample}")?;
                log.flush()?
            }
            samples.push(sample);
        }
    }
    let grants = e.policy().epoch;
    ensure!(
        e.restores == u64::from(rounds) * jobs.len() as u64
            && e.compared == e.restores * 8 * (1 << 20)
            && e.workers.values().all(|w| w.pending.is_none())
            && start.elapsed().as_secs() >= duration,
        "Incomplete CUDA verification."
    );
    Ok(
        json!({"devices_tested":devices,"samples":samples,"grants":grants,"switches":grants-1,"restores":e.restores,"active_s":start.elapsed().as_secs_f64(),"bytes":e.compared,"max_wait_ms":e.max_wait,"retries":e.retries}),
    )
}
