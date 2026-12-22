//! A disposable Rust scheduling process. Its only authority is to propose
//! an index in a single, ordered demand sample. Worker custodians, epochs,
//! CUDA mappings and the final Lean lease check stay in the guardian.
use super::*;
use std::{
    cell::RefCell,
    io::{BufRead, BufReader},
    process::Child,
    sync::mpsc,
};

pub struct Pipe {
    pub child: Child,
    reply: mpsc::Receiver<String>,
    write: Option<mpsc::SyncSender<String>>,
}
impl Drop for Pipe {
    fn drop(&mut self) {
        // Closing the channel closes stdin. Let a responsive scheduler
        // reap its own Lean child before the supervisor exits. A stalled
        // child cannot hold up recovery indefinitely.
        self.write.take();
        let start = Instant::now();
        while start.elapsed() < Duration::from_millis(400) {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Pipe {
    pub fn launch(cmd: &mut Command, limit: u64) -> Result<Self> {
        let mut child = silent(cmd)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let mut stream = BufReader::new(child.stdout.take().context("Missing scheduler pipe.")?);
        let (send, reply) = mpsc::sync_channel(1);
        let mut stdin = child.stdin.take().context("Missing scheduler input.")?;
        let (write, requests) = mpsc::sync_channel::<String>(1);
        let pipe = Self {
            child,
            reply,
            write: Some(write),
        };
        std::thread::Builder::new()
            .name("policy replies".into())
            .spawn(move || {
                while let Ok(line) = requests.recv() {
                    if writeln!(stdin, "{line}").is_err() {
                        break;
                    }
                    let mut s = String::new();
                    if stream.by_ref().take(limit).read_line(&mut s).is_err()
                        || !s.ends_with('\n')
                        || send.send(s.trim_end().to_string()).is_err()
                    {
                        break;
                    }
                }
            })?;
        Ok(pipe)
    }
    pub fn send(&mut self, line: &str) -> Result<String> {
        // Bound both halves of the exchange, including a full pipe if a
        // suspended scheduler never reads a large inventory.
        self.write
            .as_ref()
            .context("Scheduler stopped.")?
            .try_send(line.to_owned())
            .map_err(|_| anyhow::anyhow!("Scheduler stopped."))?;
        Ok(self
            .reply
            .recv_timeout(Duration::from_secs(5))
            .context("Decision timed out or disconnected.")?)
    }
}

#[derive(Default)]
struct Planner {
    pipe: Option<Pipe>,
    generation: u64,
    serial: u64,
    restarts: u64,
    heartbeat: Option<Instant>,
    retry: Option<Instant>,
    inventory: V,
}
thread_local! { static PLANNER: RefCell<Option<Planner>>=const { RefCell::new(None) }; }

fn validate(reply: &V, generation: u64, serial: u64, count: usize) -> Result<usize> {
    ensure!(
        reply["generation"] == generation && reply["serial"] == serial,
        "Stale scheduling decision."
    );
    let choice = reply["choice"].as_u64().context("Invalid selection.")?;
    ensure!(choice <= count as u64, "Invalid policy selection.");
    Ok(choice as usize)
}
impl Planner {
    fn send(&mut self, q: &V, n: usize) -> Result<usize> {
        self.serial = self.serial.checked_add(1).context("Sequence exhausted.")?;
        let wire = json!({"generation":self.generation,"serial":self.serial,"request":q});
        let reply = self
            .pipe
            .as_mut()
            .context("No scheduler.")?
            .send(&wire.to_string())?;
        validate(
            &serde_json::from_str(&reply)?,
            self.generation,
            self.serial,
            n,
        )
    }
    fn connect(&mut self) -> Result<()> {
        self.pipe.take();
        self.generation = self
            .generation
            .checked_add(1)
            .context("Generation exhausted.")?;
        self.pipe = Some(Pipe::launch(
            Command::new(env::current_exe()?).arg("--scheduler"),
            1024,
        )?);
        let res = self.send(&json!({"sync":self.inventory}), 0);
        if res.is_err() {
            self.pipe.take();
        }
        res?;
        if self.generation > 1 {
            self.restarts += 1;
        }
        self.retry = None;
        self.heartbeat = Some(Instant::now());
        Ok(())
    }
    fn request(&mut self, q: &V, n: usize) -> Result<usize> {
        if self.retry.is_some_and(|t| t > Instant::now()) {
            bail!("Scheduler reconnect pending.")
        }
        if self.pipe.is_some() {
            if let Ok(i) = self.send(q, n) {
                return Ok(i);
            }
        }
        // One replacement, on new exclusive pipes. The old scheduler has
        // no access to worker IPC. Only repeat the pure selection request.
        if let Ok(i) = self.connect().and_then(|_| self.send(q, n)) {
            return Ok(i);
        }
        self.pipe.take();
        self.retry = Some(Instant::now() + Duration::from_secs(2));
        bail!("Scheduler unavailable. Existing leases preserved.")
    }
}

pub fn start() {
    PLANNER.with(|p| *p.borrow_mut() = Some(Planner::default()));
}
pub fn shutdown() {
    PLANNER.with(|p| {
        p.borrow_mut().take();
    });
}

pub fn monitor(state: &mut V, changed: bool) {
    PLANNER.with(|p| {
        let mut slot = p.borrow_mut();
        let Some(s) = slot.as_mut() else { return };
        let previous = state["scheduler"]["restarts"].as_u64().unwrap_or(0);
        let due = s.heartbeat.is_none_or(|t| t.elapsed() >= Duration::from_secs(1));
        if changed || s.inventory.is_null() || due {
            let rows = state["instances"].as_object().unwrap().values()
                .map(|v| json!([v["row"], v["pid"], v["worker_created"], v["gpu"], v["gpu_uuids"], v["resume_pending"]]))
                .collect::<Vec<_>>();
            s.inventory = json!({"rows":rows,"owners":state["owners"]});
            let q = json!({"sync":s.inventory});
            let _ = s.request(&q, 0);
            s.heartbeat = Some(Instant::now());
        }
        let pid = s.pipe.as_ref().map(|p| p.child.id());
        if pid.is_none() {
            recovery::event(state, "scheduler", "scheduler_offline", "recovering");
        } else if previous < s.restarts {
            recovery::event(state, "scheduler", "scheduler_restarted", "recovered");
        }
        state["scheduler"] = json!({"pid":pid,"generation":s.generation,"restarts":s.restarts,"ready":pid.is_some()});
    });
}

// Tests and tools running outside the guardian use their own Lean process.
pub fn select(
    rank: u8,
    elapsed: u128,
    idle: u64,
    rapid: u8,
    waiting: &[(u8, Instant)],
) -> Option<Result<Option<usize>>> {
    PLANNER.with(|p| {
        let mut slot = p.borrow_mut();
        let s = slot.as_mut()?;
        let queue = waiting
            .iter()
            .map(|(r, t)| (*r, t.elapsed().as_millis() as u64))
            .collect::<Vec<_>>();
        let q =
            json!({"queue":queue,"rank":rank,"elapsed":elapsed as u64,"idle":idle,"rapid":rapid});
        Some(s.request(&q, queue.len()).map(|i| i.checked_sub(1)))
    })
}

pub fn run() -> Result<V> {
    let mut policy = None;
    let mut generation = None;
    let mut last = 0;
    let mut stdin = std::io::stdin().lock();
    loop {
        let mut line = String::new();
        if stdin.by_ref().take(LIMIT as u64).read_line(&mut line)? == 0 {
            break;
        }
        ensure!(line.ends_with('\n'), "Incomplete scheduling request.");
        let input: V = serde_json::from_str(&line)?;
        let g = input["generation"]
            .as_u64()
            .context("Missing generation.")?;
        let serial = input["serial"].as_u64().context("Missing serial.")?;
        ensure!(
            serial > last && generation.is_none_or(|id| id == g),
            "Stale scheduling request."
        );
        last = serial;
        let q = &input["request"];
        let choice = if let Some(rows) = q["sync"]["rows"].as_array() {
            let mut ids = std::collections::HashSet::new();
            ensure!(
                rows.len() <= 256
                    && rows
                        .iter()
                        .all(|r| r[0].is_string() && r[1].is_u64() && ids.insert(&r[0])),
                "Invalid live inventory."
            );
            generation = Some(g);
            0
        } else {
            ensure!(generation == Some(g), "Scheduler needs reconciliation.");
            let queue: Vec<(u8, u64)> = serde_json::from_value(q["queue"].clone())?;
            ensure!(
                queue.len() <= 32 && queue.iter().all(|(r, _)| (1..=3).contains(r)),
                "Invalid demand."
            );
            let number = |key: &str| q[key].as_u64().context("Invalid scheduling input.");
            if policy.is_none() {
                policy = Some(policy::Policy::new()?);
            }
            policy.as_mut().unwrap().choose(
                number("rank")?.try_into()?,
                number("elapsed")?,
                number("idle")?,
                number("rapid")?.try_into()?,
                &queue,
            )?
        };
        writeln!(
            std::io::stdout(),
            "{}",
            json!({"generation":g,"serial":serial,"choice":choice})
        )?;
    }
    Ok(V::Null)
}

#[test]
fn selection_is_bound_to_generation_request_and_queue() {
    let r = json!({"generation":4,"serial":8,"choice":2});
    assert!(validate(&r, 4, 8, 2).is_ok());
    for (g, s, n) in [(5, 8, 2), (4, 9, 2), (4, 8, 1)] {
        assert!(validate(&r, g, s, n).is_err());
    }
}
