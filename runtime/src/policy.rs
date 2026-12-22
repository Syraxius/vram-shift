//! Replay Lean decisions after a policy exit. Never replay device operations.
use super::*;
use std::{
    io::{BufRead, BufReader},
    process::{Child, ChildStdout},
};
struct Engine {
    child: Child,
    stdout: BufReader<ChildStdout>,
}
impl Drop for Engine {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
impl Engine {
    fn open(path: &Path, retired: u64) -> Result<Self> {
        let mut child = silent(Command::new(path).arg("--live").arg(retired.to_string()))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let stdout = BufReader::new(child.stdout.take().unwrap());
        let mut engine = Self { child, stdout };
        ensure!(
            engine.send("choose image llm")? == "llm",
            "Invalid Lean policy."
        );
        Ok(engine)
    }
    fn send(&mut self, s: &str) -> Result<String> {
        writeln!(self.child.stdin.as_mut().context("Policy stopped.")?, "{s}")?;
        let mut reply = String::new();
        self.stdout.by_ref().take(128).read_line(&mut reply)?;
        ensure!(reply.ends_with('\n'), "Incomplete policy response.");
        Ok(reply.trim().to_string())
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
        let ages = waiting
            .iter()
            .map(|(r, t)| format!("{}/{}", class(*r), t.elapsed().as_millis()))
            .collect::<Vec<_>>()
            .join(" ");
        let n = self
            .call(&format!("pick {rank} {elapsed} {idle} {ages}"))?
            .parse::<usize>()?;
        ensure!(n <= waiting.len(), "Invalid policy selection.");
        if n > 0 && rank > 0 && self.rapid >= 3 {
            let (requested, since) = waiting[n - 1];
            let age = since.elapsed().as_millis();
            let rapid = self.rapid;
            let cmd = format!("cool {rapid} {elapsed} {rank} {requested} {age}");
            match self.call(&cmd)?.as_str() {
                "wait" => return Ok(None),
                "ok" => (),
                _ => bail!("Invalid cooldown decision."),
            }
        }
        Ok(n.checked_sub(1))
    }
}
