//! Replay Lean decisions after a policy exit. Never replay device operations.
use super::*;
use scheduler::Pipe as Engine;
impl Engine {
    fn open(path: &Path, retired: u64) -> Result<Self> {
        let mut engine = Self::launch(
            Command::new(path).arg("--live").arg(retired.to_string()),
            128,
        )?;
        ensure!(
            engine.send("choose image llm")? == "llm",
            "Invalid Lean policy."
        );
        Ok(engine)
    }
}
pub struct Policy {
    exe: PathBuf,
    engine: Engine,
    retired: u64,
    journal: Vec<(String, String)>,
    opened: Option<(String, u64)>,
    pub epoch: u64,
    pub restarts: u64,
    last_open: Option<Instant>,
    rapid: u8,
    certified: Option<(u64, u64)>,
}
pub fn class(rank: u8) -> &'static str {
    match rank {
        3 => "llm",
        2 => "image",
        1 => "video",
        _ => unreachable!(),
    }
}
impl Policy {
    pub fn new() -> Result<Self> {
        let exe = root()?
            .join("build")
            .join(format!("vramshift-policy{}", env::consts::EXE_SUFFIX));
        Self::at(exe)
    }
    pub fn at(exe: PathBuf) -> Result<Self> {
        Ok(Self {
            engine: Engine::open(&exe, 0)?,
            exe,
            retired: 0,
            journal: vec![],
            opened: None,
            epoch: 0,
            restarts: 0,
            certified: None,
            last_open: None,
            rapid: 0,
        })
    }
    #[cfg(windows)]
    pub fn pid(&self) -> u32 {
        self.engine.child.id()
    }
    pub fn restart_test(&mut self) -> Result<()> {
        self.engine.child.kill()?;
        self.engine.child.wait()?;
        Ok(())
    }
    pub fn call(&mut self, cmd: &str) -> Result<String> {
        let reply = match self.engine.send(cmd) {
            Ok(r) => r,
            Err(_) => {
                let mut other = Engine::open(&self.exe, self.retired)?;
                for (command, expected) in &self.journal {
                    ensure!(&other.send(command)? == expected, "Lean replay diverged.")
                }
                self.engine = other;
                self.restarts += 1;
                self.engine.send(cmd)?
            }
        };
        match cmd.split_whitespace().next() {
            Some("parked" | "departed" | "rollback") if reply == "ok" => {
                self.retired = cmd.split_whitespace().last().unwrap().parse()?;
                self.journal.clear();
                self.opened = None;
            }
            Some("claim" | "restored" | "pause" | "drained" | "copied") if reply != "denied" => {
                self.journal.push((cmd.to_owned(), reply.clone()))
            }
            _ => (),
        }
        Ok(reply)
    }
    pub fn authorize(&mut self, mask: u64, occupied: u64) -> Result<()> {
        // A pure Lean decision over the same two sets is reusable.
        if self.certified == Some((mask, occupied)) {
            return Ok(());
        }
        ensure!(
            mask != 0 && self.call(&format!("group {mask} {occupied}"))? == mask.to_string(),
            "GPU group denied."
        );
        self.certified = Some((mask, occupied));
        Ok(())
    }
    pub fn claim(&mut self, rank: u8) -> Result<()> {
        let name = class(rank);
        let next = self.epoch + 1;
        ensure!(
            self.call(&format!("claim {name}"))? == format!("{name} {next}"),
            "Lean refused grant."
        );
        self.epoch = next;
        Ok(())
    }
    pub fn ack(&mut self, action: &str, rank: u8) -> Result<()> {
        let name = class(rank);
        let epoch = self.epoch;
        ensure!(
            self.call(&format!("{action} {name} {epoch}"))? == "ok",
            "Lease denied at {action}."
        );
        Ok(())
    }
    pub fn permit(&mut self, action: &str, rank: u8) -> Result<()> {
        let name = class(rank);
        let epoch = self.epoch;
        let phase = self.call(&format!("phase {name} {epoch}"))?;
        let permitted = match phase.as_str() {
            "running" if self.opened == Some((name.into(), epoch)) => {
                matches!(action, "pause" | "status")
            }
            "running" => action == "open",
            "restoring" => action == "restore",
            "copying" => matches!(action, "copy" | "keep" | "spill"),
            "unmapping" => action == "unmap",
            _ => false,
        };
        ensure!(permitted, "Lean refused {action} in {phase}.");
        Ok(())
    }
    pub fn opened(&mut self, rank: u8) -> Result<()> {
        self.permit("open", rank)?;
        self.opened = Some((class(rank).into(), self.epoch));
        self.rapid = if self
            .last_open
            .is_some_and(|t| t.elapsed() < Duration::from_millis(1200))
        {
            self.rapid.saturating_add(1)
        } else {
            0
        };
        self.last_open = Some(Instant::now());
        Ok(())
    }
    pub fn pick(
        &mut self,
        rank: u8,
        elapsed: u128,
        idle: u64,
        waiting: &[(u8, Instant)],
    ) -> Result<Option<usize>> {
        if waiting.is_empty() {
            return Ok(None);
        }
        if let Some(reply) = scheduler::select(rank, elapsed, idle, self.rapid, waiting) {
            // A temporary outage means no new selection. Keep the current
            // owner and let the heartbeat reconcile a fresh scheduler.
            return Ok(reply.unwrap_or(None));
        }
        let q = waiting
            .iter()
            .map(|(r, t)| (*r, t.elapsed().as_millis() as u64))
            .collect::<Vec<_>>();
        Ok(self
            .choose(rank, elapsed as u64, idle, self.rapid, &q)?
            .checked_sub(1))
    }
    pub fn choose(
        &mut self,
        rank: u8,
        elapsed: u64,
        idle: u64,
        rapid: u8,
        waiting: &[(u8, u64)],
    ) -> Result<usize> {
        let ages = waiting
            .iter()
            .map(|(r, t)| format!("{}/{t}", class(*r)))
            .collect::<Vec<_>>()
            .join(" ");
        let n = self
            .call(&format!("pick {rank} {elapsed} {idle} {ages}"))?
            .parse::<usize>()?;
        ensure!(n <= waiting.len(), "Invalid policy selection.");
        if n > 0 && rank > 0 && rapid >= 3 {
            let (requested, age) = waiting[n - 1];
            match self
                .call(&format!("cool {rapid} {elapsed} {rank} {requested} {age}"))?
                .as_str()
            {
                "wait" => return Ok(0),
                "ok" => (),
                _ => bail!("Invalid cooldown decision."),
            }
        }
        Ok(n)
    }
}
