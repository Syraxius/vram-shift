//! The receive counter and the CUDA driver are the only native handoff boundaries.
use crate::{
    catalog::App,
    policy::{class, Policy},
    session::Owned,
    *,
};
use std::{
    collections::BTreeMap,
    os::{
        fd::{AsRawFd, FromRawFd, OwnedFd},
        unix::process::CommandExt,
    },
    sync::atomic::{AtomicU32, Ordering::SeqCst},
};
// CUDA CUcheckpointLockArgs. Only acquiring the lock has a driver timeout.
#[repr(C)]
#[derive(Default)]
struct LockArgs {
    timeout_ms: u32,
    reserved0: u32,
    reserved1: [u64; 7],
}
const RUNNING: i32 = 0;
const LOCKED: i32 = 1;
const PARKED: i32 = 2;
struct Gate {
    map: std::ptr::NonNull<AtomicU32>,
}
impl Drop for Gate {
    fn drop(&mut self) {
        unsafe {
            libc::munmap(self.map.as_ptr().cast(), 16);
        }
    }
}
impl Gate {
    fn create() -> Result<(Self, OwnedFd)> {
        // SAFETY: A dedicated 16-byte, page-aligned shared mapping, owned until
        // the worker is reaped. linux_activity.c uses the first three atomic
        // words. The optional managed worker uses the fourth.
        unsafe {
            let fd = libc::memfd_create(c"vramshift".as_ptr(), libc::MFD_CLOEXEC);
            ensure!(fd >= 0, "Cannot create activity counter");
            let handle = OwnedFd::from_raw_fd(fd);
            ensure!(libc::ftruncate(fd, 16) == 0, "Cannot size activity counter");
            let ptr = libc::mmap(
                std::ptr::null_mut(),
                16,
                libc::PROT_READ | libc::PROT_WRITE,
                libc::MAP_SHARED,
                fd,
                0,
            );
            ensure!(ptr != libc::MAP_FAILED, "Cannot map activity counter");
            Ok((
                Self {
                    map: std::ptr::NonNull::new(ptr.cast()).context("Invalid mapping")?,
                },
                handle,
            ))
        }
    }
    fn word(&self, i: usize) -> &AtomicU32 {
        assert!(i < 4);
        unsafe { &*self.map.as_ptr().add(i) }
    }
    // One guardian, one in-flight request. A timeout never counts as a drain.
    fn drain_managed(&self) -> Result<()> {
        const DRAIN: u32 = 2;
        let m = self.word(3);
        ensure!(
            self.word(0).load(SeqCst) == 1 && m.compare_exchange(1, DRAIN, SeqCst, SeqCst).is_ok(),
            "Managed worker is not ready."
        );
        // SAFETY: the shared word is aligned and mapped throughout the wake.
        unsafe {
            libc::syscall(libc::SYS_futex, m.as_ptr(), libc::FUTEX_WAKE, 1);
        }
        let start = Instant::now();
        while m.load(SeqCst) == DRAIN && start.elapsed() < Duration::from_secs(15) {
            std::thread::sleep(Duration::from_millis(1));
        }
        ensure!(
            m.load(SeqCst) == 1,
            "CUDA managed transfer failed or timed out."
        );
        Ok(())
    }
    fn hold(&self, b: bool) {
        self.word(0).store(b as u32, SeqCst)
    }
    fn count(&self) -> u32 {
        self.word(1).load(SeqCst)
    }
}
struct Driver(libloading::Library);
impl Driver {
    fn new() -> Result<Self> {
        unsafe {
            let lib = libloading::Library::new("libcuda.so.1")
                .context("NVIDIA CUDA driver unavailable.")?;
            ensure!(
                lib.get::<unsafe extern "C" fn(u32) -> i32>(b"cuInit\0")?(0) == 0,
                "CUDA initialization failed."
            );
            for name in ["GetState", "Lock", "Checkpoint", "Restore", "Unlock"] {
                let _ = lib
                    .get::<CudaFn>(format!("cuCheckpointProcess{name}\0").as_bytes())
                    .context("Driver lacks process checkpoint support.")?;
            }
            Ok(Self(lib))
        }
    }
    fn call(&self, worker: &Worker, action: &str) -> Result<i32> {
        ensure!(worker.alive(), "Worker exited.");
        if matches!(action, "Checkpoint" | "Restore") {
            if let Some(storage) = &worker.storage {
                storage
                    .borrow_mut()
                    .operate(worker.engine as i32, action == "Restore")?;
                return Ok(0);
            }
        }
        let mut state = -1i32;
        let mut lock = LockArgs {
            timeout_ms: 1800,
            ..Default::default()
        };
        let arg = if action == "Lock" {
            std::ptr::addr_of_mut!(lock).cast()
        } else if action == "GetState" {
            std::ptr::addr_of_mut!(state).cast()
        } else {
            std::ptr::null_mut()
        };
        let rc = unsafe {
            self.0
                .get::<CudaFn>(format!("cuCheckpointProcess{action}\0").as_bytes())?(
                worker.engine as i32,
                arg,
            )
        };
        if action == "GetState" && rc == 3 {
            bail!("CUDA GetState failed (3). Check that this app loaded its CUDA backend and initialized the GPU.");
        }
        ensure!(rc == 0, "CUDA {action} failed ({rc})");
        Ok(state)
    }
    fn expect(&self, w: &Worker, s: i32) -> Result<()> {
        ensure!(
            self.call(w, "GetState")? == s,
            "Unexpected CUDA checkpoint state."
        );
        Ok(())
    }
}
#[path = "checkpoint.rs"]
mod checkpoint;
type CudaFn = unsafe extern "C" fn(i32, *mut libc::c_void) -> i32;

struct Worker {
    child: Guardian,
    pid: u32,
    born: u64,
    plan: groups::Placement,
    gate: Gate,
    native_peak: Option<u64>,
    managed: bool,
    storage: Option<std::cell::RefCell<checkpoint::Storage>>,
    server: server::Server,
    rank: u8,
    engine: u32,
    created: u64,
    baseline: u32,
    pending: Option<Instant>,
    preempt: bool,
    // An interrupted job has no reason to send a new HTTP request. It must
    // stay eligible even when no client polls its status.
    resume: bool,
}
fn basalt(pid: u32, dir: &str) -> Result<u32> {
    let target = fs::canonicalize(Path::new(dir).join("bin/basalt"))?;
    let mut matches = std::collections::BTreeSet::new();
    for task in fs::read_dir(format!("/proc/{pid}/task"))?.flatten() {
        for id in fs::read_to_string(task.path().join("children"))
            .unwrap_or_default()
            .split_whitespace()
        {
            let exe = fs::read_link(format!("/proc/{id}/exe")).ok();
            if exe.as_ref() == Some(&target)
                && fs::read(format!("/proc/{id}/cmdline"))?
                    .split(|b| *b == 0)
                    .nth(1)
                    == Some(b"--serve".as_slice())
            {
                matches.insert(id.parse::<u32>()?);
            }
        }
    }
    ensure!(matches.len() == 1, "Expected one local Basalt engine.");
    Ok(*matches.first().unwrap())
}
pub fn guard(msg: &str) -> Result<()> {
    let (a, plan, managed, n): (App, groups::Placement, bool, i32) = serde_json::from_str(msg)?;
    ensure!(n > 2, "Missing gate.");
    catalog::validate(&a, false)?;
    let mut cmd = session::command(&a)?;
    if managed {
        cmd.env("GGML_CUDA_ENABLE_UNIFIED_MEMORY", "1");
    } else if a["Adapter"] == "llama" {
        ensure!(
            env::var_os("GGML_CUDA_ENABLE_UNIFIED_MEMORY").is_none(),
            "Remove inherited GGML_CUDA_ENABLE_UNIFIED_MEMORY or select managed mode."
        );
    }
    let parent = std::process::id();

    if plan.multi_host {
        cmd.env("CUDA_VISIBLE_DEVICES", plan.ids.join(","));
    }
    let cpus = planning::affinity(&a)?;
    cmd.env_remove(planning::CPUS)
        .env_remove(groups::LANE)
        .env_remove("VRAMSHIFT_CHECKPOINT")
        .env_remove("VRAMSHIFT_BACKING_FILE")
        .env_remove("VRAMSHIFT_BACKING_FREE_MIB")
        .env("NVSB_ACTIVITY_FD", n.to_string())
        .env("NVSB_ACTIVITY_PORT", catalog::port(&a)?.to_string())
        .env(
            "LD_PRELOAD",
            root()?.join(if managed {
                "build/managed.so"
            } else {
                "build/activity.so"
            }),
        );
    // Only async-signal-safe syscalls between fork and exec. The counter
    // descriptor stays close-on-exec in the parent.
    unsafe {
        cmd.pre_exec(move || {
            if let Some(mask) = cpus {
                let mut set = std::mem::zeroed::<libc::cpu_set_t>();
                for i in 0..64 {
                    if mask & (1u64 << i) != 0 {
                        libc::CPU_SET(i, &mut set);
                    }
                }
                // Reject silent cpuset truncation before executing the target.
                let mut got = std::mem::zeroed::<libc::cpu_set_t>();
                if libc::sched_setaffinity(0, size_of_val(&set), &set) != 0
                    || libc::sched_getaffinity(0, size_of_val(&got), &mut got) != 0
                    || !libc::CPU_EQUAL(&set, &got)
                {
                    return Err(std::io::Error::from_raw_os_error(libc::EINVAL));
                }
            }
            if libc::fcntl(n, libc::F_SETFD, 0) < 0
                || libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL, 0, 0, 0) != 0
                || libc::getppid() != parent as i32
            {
                return Err(std::io::Error::from_raw_os_error(libc::ECHILD));
            }
            Ok(())
        });
    }
    let mut child = Owned(cmd.spawn()?);
    unsafe {
        libc::close(n);
    }
    let pid = child.0.id();

    session::ready(pid)?;
    // An orderly stop closes the supervisor's private input pipe. Reap
    // our own app before exiting, even under a PID 1 that never waits.
    // Parent-death signals remain the fallback for an abrupt crash.
    let mut pipe = libc::pollfd {
        fd: libc::STDIN_FILENO,
        events: libc::POLLIN,
        revents: 0,
    };
    while child.0.try_wait()?.is_none() {
        // SAFETY: one live pollfd, valid throughout the call. No other
        // messages are sent on this pipe after the launch description.
        match unsafe { libc::poll(&mut pipe, 1, 250) } {
            -1 => {
                let error = std::io::Error::last_os_error();
                if error.kind() != std::io::ErrorKind::Interrupted {
                    return Err(error.into());
                }
            }
            0 => (),
            _ => return child.close(),
        }
    }
    Ok(())
}

struct Guardian {
    process: Owned,
}
impl Guardian {
    fn id(&self) -> u32 {
        self.process.0.id()
    }
    fn close(&mut self) -> Result<()> {
        self.process.0.stdin.take();
        let start = Instant::now();
        while self.process.0.try_wait()?.is_none() {
            ensure!(
                start.elapsed() < Duration::from_secs(10),
                "Waiting for the app guardian to stop its worker."
            );
            std::thread::sleep(Duration::from_millis(10));
        }
        Ok(())
    }
}
impl Drop for Guardian {
    fn drop(&mut self) {
        // Also cover failures between launch and readiness.
        let _ = self.close();
    }
}
impl Worker {
    fn alive(&self) -> bool {
        host::started(self.engine) == Some(self.created)
            && host::started(self.pid) == Some(self.born)
            && host::started(self.child.id()).is_some()
    }
    fn spawn(a: &App, plan: &groups::Placement) -> Result<Self> {
        ensure!(
            env::var_os("LD_PRELOAD").is_none() && env::var_os("CUDA_INJECTION64_PATH").is_none(),
            "Remove other preload libraries."
        );
        let settings = catalog::env_vars(a, false)?;
        let mode = settings.get("VRAMSHIFT_CHECKPOINT").map(String::as_str);
        let managed = mode == Some("managed");
        let native_peak = if !plan.multi_host && mode.is_none() {
            settings
                .get("VRAMSHIFT_WORKING_SET_MIB")
                .map(|v| v.parse())
                .transpose()?
        } else {
            None
        };
        if managed {
            ensure!(
                !plan.multi_host
                    && a["Adapter"] == "llama"
                    && !settings.contains_key("VRAMSHIFT_BACKING_FILE"),
                "Managed memory requires one Linux GPU and an idle-capable llama.cpp server."
            );
            let (manifest, _) = kit::inventory(&root()?)?;
            ensure!(
                manifest["files"]["build/managed.so"].is_string(),
                "Missing managed activity gate."
            );
        }
        let storage = if mode == Some("stream") {
            Some(std::cell::RefCell::new(checkpoint::Storage::new(
                &settings,
            )?))
        } else {
            None
        };
        let (gate, fd) = Gate::create()?;
        let n = fd.as_raw_fd();
        let mut cmd = Command::new(env::current_exe()?);
        let parent = std::process::id();
        // The launcher is the only parent allowed to supply this shared gate.
        unsafe {
            cmd.pre_exec(move || {
                if libc::fcntl(n, libc::F_SETFD, 0) < 0
                    || libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL, 0, 0, 0) != 0
                    || libc::getppid() != parent as i32
                {
                    return Err(std::io::Error::from_raw_os_error(libc::ECHILD));
                }
                Ok(())
            });
        }
        let (process, pid, born) = session::custodian(cmd, &(a, plan, managed, n))?;
        let child = Guardian { process };
        drop(fd);
        let server = server::Server::new(a, pid)?;
        server.ready()?;
        ensure!(
            gate.word(2).load(SeqCst) != 0 && gate.count() > 0,
            "Server bypassed the activity gate."
        );
        if managed {
            ensure!(
                gate.word(3).load(SeqCst) == 1,
                "Managed allocation was not observed or the driver lacks concurrent access."
            );
        }
        let engine = if a["Adapter"] == "basalt" {
            basalt(pid, &a["Folder"])?
        } else {
            pid
        };
        let created = host::started(engine).context("Worker exited during launch")?;
        Ok(Self {
            child,
            pid,
            born,
            plan: plan.clone(),
            gate,
            native_peak,
            storage,
            managed,
            server,
            engine,
            created,
            rank: a["Rank"].parse()?,
            baseline: 0,
            pending: None,
            preempt: a.get("LinuxPreempt").is_some_and(|v| v == "true")
                && a["Adapter"] == "comfy"
                && a["Standalone"] == "false",
            resume: false,
        })
    }
}
#[derive(Default)]
pub struct Engine {
    workers: BTreeMap<String, Worker>,
    pub(super) owner: Option<String>,
    // From the first restore call until confirmed admission or rollback,
    // the GPU set cannot be offered to a different engine.
    uncertain: Option<String>,
    pending_rollback: bool,
    runtime: Option<(Driver, Policy)>,
    since: Option<Instant>,
    retry: Option<Instant>,
}
fn record(state: &mut V, key: &str, action: &str, epoch: u64, t: Instant) {
    let id = state["instances"][key]["row"].clone();
    let managed = state["instances"][key]["managed_memory"] == true;
    let mut event =
        json!({"row":id,"action":action,"epoch":epoch,"ms":t.elapsed().as_millis() as u64});
    if managed {
        event["managed_memory"] = json!(true);
    }
    session::record_transfer(state, event);
}
fn freeze_mode(
    gate: &Gate,
    managed: bool,
    mut call: impl FnMut(&str) -> Result<i32>,
) -> Result<()> {
    gate.hold(true);
    ensure!(
        call("GetState")? == RUNNING,
        "Unexpected CUDA checkpoint state."
    );
    if let Err(e) = call("Lock") {
        // A timeout is retryable only if the driver confirms the worker
        // is still running. Never wake a gate in an ambiguous state.
        ensure!(
            call("GetState")? == RUNNING,
            "Unexpected CUDA checkpoint state."
        );
        gate.hold(false);
        return Err(e);
    }
    ensure!(
        call("GetState")? == LOCKED,
        "Unexpected CUDA checkpoint state."
    );
    if managed {
        return Ok(());
    }
    if let Err(e) = call("Checkpoint") {
        ensure!(
            call("GetState")? == LOCKED,
            "Unexpected CUDA checkpoint state."
        );
        call("Unlock")?;
        ensure!(
            call("GetState")? == RUNNING,
            "Unexpected CUDA checkpoint state."
        );
        gate.hold(false);
        return Err(e);
    }
    ensure!(
        call("GetState")? == PARKED,
        "Unexpected CUDA checkpoint state."
    );
    Ok(())
}

fn demand(owner: bool, resume: bool, baseline: u32, count: u32) -> bool {
    !owner && (resume || count != baseline)
}

impl Engine {
    fn park(&mut self, state: &mut V, request: Option<u8>) -> Result<()> {
        let Some(key) = self.owner.clone() else {
            return Ok(());
        };
        let w = self.workers.get_mut(&key).unwrap();
        let (d, p) = self.runtime.as_mut().unwrap();
        let hw = host::hardware()?;
        let cards = w.plan.cards(&hw)?;
        let required = cards
            .iter()
            .map(|c| c["total"].as_u64().unwrap())
            .sum::<u64>();
        let ram = host::ram()?;
        // Keep the board-sized guard by default. Only a measured, native
        // single-card row may take the narrower path. Check again after
        // CUDA Lock, when the process can no longer grow its working set.
        let check_locked = ram <= required + 2048;
        let fits = |p: &mut policy::Policy, sample: &V, available: u64| -> Result<bool> {
            let Some(peak) = w.native_peak else {
                return Ok(false);
            };
            if sample["cards"].as_array().map(Vec::len) != Some(1)
                || sample["total"] != required
                || w.plan.cards(sample)?.len() != 1
            {
                return Ok(false);
            }
            let free = sample["free"].as_u64().context("Missing free memory.")?;
            Ok(p.call(&format!("park-budget {required} {free} {peak} {available}"))? == "ok")
        };
        if check_locked && !fits(p, &hw, ram)? {
            recovery::worker(state, &key, "memory_pressure", "waiting");
            bail!("Insufficient available RAM for checkpoint.");
        }
        p.permit("pause", w.rank)?;
        let before_probe = w.gate.count();
        let busy = !w.server.idle()?;
        if busy {
            let Some(rank) = request else {
                recovery::worker(state, &key, "safe_point", "waiting");
                bail!("Waiting for an idle server before switching.");
            };
            if p.call(&format!(
                "interrupt {} {} {} {}",
                class(w.rank),
                p.epoch,
                class(rank),
                u8::from(w.preempt)
            ))? != "ok"
            {
                recovery::worker(state, &key, "safe_point", "waiting");
                bail!("Waiting for an idle server before switching.");
            }
        }
        w.baseline = w.gate.count();
        let t = Instant::now();
        if w.managed {
            ensure!(!busy, "Managed handoff requires idle.");
            w.gate.hold(true);
            // Any later arrivals remain pending across the handoff.
            w.baseline = w.gate.count();
            // Synchronize submitted work on the allocation context. Lock then
            // prevents further CUDA submissions. Never pass UVM to Checkpoint.
            let prepared = w.gate.drain_managed().and_then(|_| {
                let command = format!(
                    "uvm-lock {} {} {} {} {} {} {}",
                    class(w.rank),
                    p.epoch,
                    u8::from(!busy),
                    w.gate.word(0).load(SeqCst),
                    w.gate.word(3).load(SeqCst),
                    before_probe,
                    w.baseline
                );
                ensure!(p.call(&command)? == "ok", "Managed handoff refused.");
                Ok(())
            });
            if let Err(e) = prepared {
                // Still the only owner. A failed fence grants no other lease.
                d.expect(w, RUNNING)?;
                w.gate.hold(false);
                return Err(e);
            }
        }
        let mut pressure = false;
        if let Err(e) = freeze_mode(&w.gate, w.managed, |name| {
            if check_locked && name == "Checkpoint" {
                pressure = true;
                ensure!(
                    fits(p, &host::hardware()?, host::ram()?)?,
                    "Insufficient available RAM after CUDA lock."
                );
                pressure = false;
            }
            d.call(w, name)
        }) {
            if w.storage.as_ref().is_some_and(|s| s.borrow().incomplete())
                || d.expect(w, RUNNING).is_err()
            {
                recovery::worker(state, &key, "checkpoint_unconfirmed", "intervention");
                self.uncertain = Some(key.clone());
                self.pending_rollback = false;
            } else if pressure {
                recovery::worker(state, &key, "memory_pressure", "waiting");
            } else {
                recovery::worker(state, &key, "safe_point", "waiting");
            }
            return Err(e);
        }
        recovery::cleared(state, &key, "parked");
        w.resume = busy;
        state["instances"][&key]["resume_pending"] = json!(busy);
        for op in ["pause", "drained", "copied", "parked"] {
            p.ack(op, w.rank)?
        }
        state["instances"][&key]["gpu"] = json!("Parked");
        state["owner"] = V::Null;
        self.owner = None;
        record(state, &key, "Saved", p.epoch, t);
        Ok(())
    }
    fn grant(
        &mut self,
        key: &str,
        app: Option<(&App, &groups::Placement)>,
        state: &mut V,
    ) -> Result<()> {
        ensure!(self.owner.is_none(), "Lease still held.");
        let t = Instant::now();
        let (d, p) = self.runtime.as_mut().unwrap();
        let rank = if let Some((a, _)) = app {
            a["Rank"].parse()?
        } else {
            self.workers[key].rank
        };
        p.claim(rank)?;
        p.permit("restore", rank)?;
        let prepared = (|| -> Result<()> {
            if let Some((a, plan)) = app {
                let w = Worker::spawn(a, plan)?;
                d.expect(&w, RUNNING)?;
                state["instances"][key] = session::info(a, w.pid)?;
                state["instances"][key]["guardian_pid"] = json!(w.child.id());
                state["instances"][key]["engine_pid"] = json!(w.engine);
                state["instances"][key]["engine_created"] = json!(w.created);
                if w.managed {
                    state["instances"][key]["managed_memory"] = json!(true);
                }
                self.workers.insert(key.into(), w);
            } else {
                let w = &self.workers[key];
                w.plan.cards(&host::hardware()?)?;
                if !w.managed {
                    d.expect(w, PARKED)?;
                    self.uncertain = Some(key.into());
                    self.pending_rollback = true;
                    d.call(w, "Restore")?;
                }
                d.expect(w, LOCKED)?;
            }
            Ok(())
        })();
        if let Err(e) = prepared {
            // Roll the grant back only when another lease is safe to issue.
            if app.is_none() {
                recovery::worker(state, key, "restore_deferred", "waiting");
                ensure!(
                    !self.workers[key]
                        .storage
                        .as_ref()
                        .is_some_and(|s| s.borrow().incomplete()),
                    "Incomplete checkpoint restore."
                );
                d.expect(
                    &self.workers[key],
                    if self.workers[key].managed {
                        LOCKED
                    } else {
                        PARKED
                    },
                )?;
            }
            p.ack("rollback", rank)?;
            self.uncertain = None;
            self.pending_rollback = false;
            return Err(e);
        }
        self.uncertain = Some(key.into());
        self.pending_rollback = false;
        let w = self.workers.get_mut(key).unwrap();
        p.ack("restored", rank)?;
        p.permit("open", rank)?;
        if app.is_none() {
            d.call(w, "Unlock")?;
            d.expect(w, RUNNING)?;
        }
        let observed = w.gate.word(2).load(SeqCst) != 0;
        ensure!(
            p.call(&format!(
                "admit {} {} 1 {}",
                class(rank),
                p.epoch,
                u8::from(observed)
            ))? == "ok",
            "Worker admission refused."
        );
        p.opened(rank)?;
        if app.is_none() {
            if w.storage.as_mut().is_some_and(|s| s.get_mut().confirmed()) {
                recovery::worker(state, key, "verification_repaired", "recovered");
            } else {
                recovery::cleared(state, key, "resumed");
            }
        }
        w.pending = None;
        w.resume = false;
        state["instances"][key]["resume_pending"] = json!(false);
        self.uncertain = None;
        self.owner = Some(key.into());
        self.since = Some(Instant::now());
        state["instances"][key]["gpu"] = json!("Running");
        state["owner"] = json!(key);
        state["warning"] = json!("");
        record(
            state,
            key,
            if app.is_some() { "Started" } else { "Restored" },
            p.epoch,
            t,
        );
        w.gate.hold(false);
        Ok(())
    }
    pub fn occupied(&self) -> bool {
        self.owner.is_some() || self.uncertain.is_some()
    }
    pub fn empty(&self) -> bool {
        self.workers.is_empty()
    }
    pub fn contains(&self, key: &str) -> bool {
        self.workers.contains_key(key)
    }
    // The router already received the joint admission grant from Lean.
    pub fn authorize_shared(&mut self) -> Result<()> {
        ensure!(self.empty(), "Shared lease needs a fresh worker.");
        self.runtime = Some((Driver::new()?, Policy::new()?));
        Ok(())
    }
    pub fn authorize(&mut self, mask: u64, occupied: u64) -> Result<()> {
        ensure!(
            self.uncertain.is_none(),
            "Unconfirmed GPU restore. Keep the group reserved."
        );
        if self.runtime.is_none() {
            self.runtime = Some((Driver::new()?, Policy::new()?));
        }
        self.runtime.as_mut().unwrap().1.authorize(mask, occupied)
    }
    pub fn interest(&mut self, state: &mut V) -> Result<Option<groups::Request>> {
        let mut waiting = self.collect(state)?;
        waiting.sort_by_key(|r| r.2);
        let q = waiting.iter().map(|r| (r.1, r.2)).collect::<Vec<_>>();
        Ok(self
            .runtime
            .as_mut()
            .unwrap()
            .1
            .pick(0, 0, 0, &q)?
            .map(|i| {
                let (key, rank, since) = &waiting[i];
                groups::Request {
                    rank: *rank,
                    since: *since,
                    llama: self.workers[key].server.mode == "llama",
                }
            }))
    }
    pub fn can_yield(&mut self, req: Option<&groups::Request>, _: &mut V) -> Result<()> {
        let w = &self.workers[self.owner.as_ref().context("Unconfirmed GPU restore.")?];
        let requester = req.filter(|r| r.llama).map(|r| r.rank);
        if let Some(r) = req {
            let elapsed = self.since.unwrap().elapsed().as_millis();
            ensure!(
                elapsed >= 350
                    && self
                        .runtime
                        .as_mut()
                        .unwrap()
                        .1
                        .pick(w.rank, elapsed, 250, &[(r.rank, r.since)])?
                        .is_some(),
                "Waiting for GPU group."
            );
        }
        if !w.server.idle()? {
            let p = &mut self.runtime.as_mut().unwrap().1;
            ensure!(
                requester.is_some()
                    && p.call(&format!(
                        "interrupt {} {} {} {}",
                        class(w.rank),
                        p.epoch,
                        class(requester.unwrap()),
                        u8::from(w.preempt)
                    ))? == "ok",
                "Waiting for an idle server before switching."
            );
        }
        Ok(())
    }
    pub fn yield_group(&mut self, req: Option<&groups::Request>, state: &mut V) -> Result<()> {
        self.park(state, req.filter(|r| r.llama).map(|r| r.rank))
    }
    pub fn start(&mut self, a: &App, state: &mut V, plan: &groups::Placement) -> Result<V> {
        self.park(state, None)?;
        let key = catalog::binding(a)?;
        self.grant(&key, Some((a, plan)), state)?;
        Ok(state["instances"][&key].clone())
    }
    fn retire(&mut self, key: &str, state: &mut V) -> Result<()> {
        let w = self.workers.get_mut(key).context("Worker exited.")?;
        w.child.close()?;
        let t = Instant::now();
        while host::started(w.engine) == Some(w.created) || host::started(w.pid) == Some(w.born) {
            ensure!(t.elapsed().as_secs() < 10, "App engine still running.");
            std::thread::sleep(Duration::from_millis(10))
        }
        if self.owner.as_deref() == Some(key) || self.uncertain.as_deref() == Some(key) {
            self.runtime.as_mut().unwrap().1.ack("departed", w.rank)?;
            self.uncertain = None;
            self.pending_rollback = false;
            self.owner = None;
            state["owner"] = V::Null;
        }
        self.workers.remove(key);
        state["instances"].as_object_mut().unwrap().remove(key);
        Ok(())
    }
    pub fn stop(&mut self, key: &str, state: &mut V) -> Result<()> {
        ensure!(
            !self.workers[key].resume,
            "An interrupted render is waiting to resume."
        );
        if self.owner.as_deref() == Some(key) {
            ensure!(
                self.workers[key].server.idle()?,
                "App is busy. Leave it running until its work finishes."
            );
        }
        self.retire(key, state)
    }
    fn collect(&mut self, state: &mut V) -> Result<Vec<(String, u8, Instant)>> {
        let mut waiting = vec![];
        for key in self.workers.keys().cloned().collect::<Vec<_>>() {
            let w = self.workers.get_mut(&key).unwrap();
            if !w.alive() {
                recovery::worker(state, &key, "worker_exited", "intervention");
                self.retire(&key, state)?;
                continue;
            }
            if self.owner.as_ref() != Some(&key) {
                if let Some(storage) = w.storage.as_mut() {
                    storage.get_mut().reclaim();
                }
            }
            if demand(
                self.owner.as_ref() == Some(&key),
                w.resume,
                w.baseline,
                w.gate.count(),
            ) {
                let since = *w.pending.get_or_insert_with(Instant::now);
                waiting.push((key, w.rank, since));
            }
        }
        Ok(waiting)
    }
    pub fn tick(&mut self, state: &mut V) -> Result<()> {
        if let Some(key) = self.uncertain.clone() {
            let w = &self.workers[&key];
            if !w.alive() {
                recovery::worker(state, &key, "worker_exited", "intervention");
                return self.retire(&key, state);
            }
            let (d, p) = self.runtime.as_mut().unwrap();
            if self.pending_rollback
                && !w.storage.as_ref().is_some_and(|s| s.borrow().incomplete())
                && d.expect(w, PARKED).is_ok()
            {
                // Only reconcile a failed restore before admission. Never
                // repeat Restore or Unlock after an ambiguous completion.
                p.ack("rollback", w.rank)?;
                self.pending_rollback = false;
                self.uncertain = None;
                state["instances"][&key]["gpu"] = json!("Parked");
                recovery::worker(state, &key, "restore_deferred", "waiting");
                self.retry = Some(Instant::now() + Duration::from_secs(1));
                return Ok(());
            }
            let saving = self.owner.as_ref() == Some(&key);
            recovery::worker(
                state,
                &key,
                if saving {
                    "checkpoint_unconfirmed"
                } else {
                    "restore_unconfirmed"
                },
                "intervention",
            );
            state["instances"][&key]["gpu"] = json!(if saving {
                "Checkpoint unconfirmed"
            } else {
                "Restore unconfirmed"
            });
            bail!("Unconfirmed GPU restore. Keeping the group reserved.")
        }
        if self.workers.is_empty() {
            return Ok(());
        }
        if self.retry.is_some_and(|time| time > Instant::now()) {
            return Ok(());
        }
        self.retry = Some(Instant::now() + Duration::from_secs(1));
        let mut waiting = self.collect(state)?;
        if waiting.is_empty() && self.owner.is_none() {
            // Fall back to idle workers only in the absence of real demand.
            waiting.extend(
                self.workers
                    .iter()
                    .map(|(k, w)| (k.clone(), w.rank, Instant::now())),
            );
        }
        if !waiting.is_empty() {
            waiting.sort_by_key(|t| t.2);
            let rank = self.owner.as_ref().map_or(0, |k| self.workers[k].rank);
            let elapsed = self.since.map_or(0, |t| t.elapsed().as_millis());
            if rank == 0 || elapsed >= 350 {
                let q = waiting.iter().map(|v| (v.1, v.2)).collect::<Vec<_>>();
                if let Some(i) = self
                    .runtime
                    .as_mut()
                    .unwrap()
                    .1
                    .pick(rank, elapsed, 250, &q)?
                {
                    let target = &self.workers[&waiting[i].0];
                    let requester =
                        (target.server.mode == "llama" && target.alive()).then_some(target.rank);
                    self.park(state, requester)?;
                    self.grant(&waiting[i].0, None, state)?;
                }
            }
        }
        self.retry = Some(Instant::now() + Duration::from_millis(60));
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn resumed_jobs_do_not_depend_on_new_network_activity() {
        assert!(demand(false, true, 17, 17));
        assert!(!demand(true, true, 17, 18));
        assert!(!demand(false, false, 17, 17));
        assert!(demand(false, false, u32::MAX, 0));
    }
    #[test]
    fn managed_lock_skips_checkpoint_and_requires_confirmation() {
        for final_state in [LOCKED, RUNNING, PARKED, 4] {
            let (gate, _fd) = Gate::create().unwrap();
            let mut script = [
                ("GetState", RUNNING),
                ("Lock", 0),
                ("GetState", final_state),
            ]
            .into_iter();
            let outcome = freeze_mode(&gate, true, |name| {
                let (expected, value) = script.next().unwrap();
                assert_eq!(expected, name);
                assert_eq!(gate.word(0).load(SeqCst), 1);
                Ok(value)
            });
            assert_eq!(outcome.is_ok(), final_state == LOCKED);
            assert!(script.next().is_none());
            assert_eq!(gate.word(0).load(SeqCst), 1);
        }
    }

    #[test]
    fn managed_fence_requires_a_closed_gate_and_fresh_ack() {
        let (gate, _fd) = Gate::create().unwrap();
        gate.word(3).store(1, SeqCst);
        assert!(gate.drain_managed().is_err());
        gate.hold(true);
        let signal = gate.word(3);
        for reply in [1, 3] {
            std::thread::scope(|scope| {
                scope.spawn(move || {
                    while signal.load(SeqCst) != 2 {
                        std::thread::yield_now();
                    }
                    signal.store(reply, SeqCst);
                });
                assert_eq!(gate.drain_managed().is_ok(), reply == 1);
            });
        }
        assert!(gate.drain_managed().is_err());
    }

    #[test]
    fn lock_layout_and_checkpoint_recovery() {
        assert_eq!(size_of::<LockArgs>(), 64);
        assert_eq!(std::mem::offset_of!(LockArgs, reserved1), 8);
        let (gate, _fd) = Gate::create().unwrap();
        let exercise = |steps: &[(&str, i32)], success: bool, held: bool| {
            gate.hold(false);
            let mut script = steps.iter();
            let result = freeze_mode(&gate, false, |action| {
                let (expected, rc) = *script.next().unwrap();
                assert_eq!(action, expected);
                assert_eq!(gate.word(0).load(SeqCst), 1);
                ensure!(rc >= 0, "simulated failure");
                Ok(rc)
            });
            assert_eq!(result.is_ok(), success);
            assert!(script.next().is_none());
            assert_eq!(gate.word(0).load(SeqCst), u32::from(held));
        };
        let run = ("GetState", RUNNING);
        let lock = ("Lock", 0);
        let locked = ("GetState", LOCKED);
        let parked = ("GetState", PARKED);
        let failed = ("Checkpoint", -1);
        exercise(&[run, lock, locked, ("Checkpoint", 0), parked], true, true);
        exercise(&[run, ("Lock", -1), run], false, false);
        exercise(&[run, ("Lock", -1), locked], false, true);
        exercise(
            &[run, lock, locked, failed, locked, ("Unlock", 0), run],
            false,
            false,
        );
        exercise(&[run, lock, locked, failed, parked], false, true);
        // A failed custom save may leave CUDA in CHECKPOINTING. Never unlock it.
        exercise(&[run, lock, locked, failed, ("GetState", 4)], false, true);
        exercise(
            &[run, lock, locked, failed, locked, ("Unlock", -1)],
            false,
            true,
        );
        exercise(&[run, lock, locked, ("Checkpoint", 0), run], false, true);
    }
}
