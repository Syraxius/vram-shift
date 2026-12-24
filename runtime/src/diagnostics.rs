//! A local receipt shared by the tray and CLI. Never persist worker data or
//! error strings. A different kit, GPU or driver needs a fresh check.
use super::*;
use serde::{Deserialize, Serialize};

const BYTES: u64 = 3 * 3 * 8 * 1024 * 1024;
#[derive(Deserialize, Serialize)]
struct Receipt {
    fingerprint: String,
    pid: u32,
    started: u64,
    completed: u8,
    failed: bool,
    seconds: u64,
    switches: u64,
    bytes: u64,
}
impl Receipt {
    fn summary(&self, alive: bool) -> V {
        let status = if self.failed {
            "failed"
        } else if self.completed == 5 && self.bytes == BYTES && self.switches >= 9 {
            "passed"
        } else if alive && self.completed < 5 {
            "running"
        } else {
            "interrupted"
        };
        json!({"status":status, "completed":self.completed.min(5), "workers":3,
            "switches":self.switches, "bytes":self.bytes, "checked_at":self.seconds})
    }
    fn save(&self) -> Result<()> {
        catalog::atomic(&data()?.join("gpu-check.json"), &serde_json::to_vec(self)?)
    }
}
fn fingerprint(device: &V) -> Result<String> {
    let manifest = sha(&read_limited(&root()?.join("manifest.json"))?);
    Ok(sha(&serde_json::to_vec(&json!([
        manifest,
        device["device"],
        device["driver"],
        device["total"],
        device["cards"]
            .as_array()
            .map(|c| c.iter().map(|d| &d["uuid"]).collect::<Vec<_>>())
    ]))?))
}
pub fn recent(device: &V) -> Option<V> {
    let path = data().ok()?.join("gpu-check.json");
    if !path.is_file() {
        return None;
    }
    let record: Receipt = serde_json::from_value(read_json(&path).ok()?).ok()?;
    if record.fingerprint != fingerprint(device).ok()? {
        return None;
    }
    Some(record.summary(record.completed < 5 && host::started(record.pid) == Some(record.started)))
}

pub fn require_pass() -> Result<()> {
    let device = host::hardware().context("Check the NVIDIA driver and nvidia-smi.")?;
    verify_pass(recent(&device))
}
fn verify_pass(receipt: Option<V>) -> Result<()> {
    ensure!(
        receipt.is_some_and(|r| r["status"] == "passed"),
        "Run Diagnostics or vramshiftctl check-gpu successfully before enabling sharing."
    );
    Ok(())
}

pub fn run(first_use: bool) -> Result<V> {
    let _exclusive = lock("requests.lock")?;
    host::ensure_idle_lab()?;
    ensure!(
        session::snapshot()?["instances"] == json!({}),
        "Finish the active session first."
    );
    let device = host::hardware().context("Check the NVIDIA driver and nvidia-smi.")?;
    if first_use {
        if let Some(v) = recent(&device) {
            return Ok(v);
        }
    }
    let pid = std::process::id();
    let mut receipt = Receipt {
        fingerprint: fingerprint(&device)?,
        pid,
        started: host::started(pid).context("Cannot identify test process.")?,
        seconds: std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_secs(),
        completed: 0,
        failed: false,
        switches: 0,
        bytes: 0,
    };
    let mut stage = |completed| {
        receipt.completed = completed;
        receipt.save()
    };
    let attempt = (|| -> Result<_> {
        stage(0)?;
        let _lease = automatic::exclusive()?;
        automatic::recheck(false)?;
        let verified = kit::verify()?;
        stage(1)?;
        kit::require_idle(&device)?;
        stage(2)?;
        #[cfg(windows)]
        let output = windows::test(3, 0, None, Some(&mut stage))?;
        #[cfg(unix)]
        let output = kit::arena(3, Some(&mut stage))?;
        ensure!(
            output["bytes"] == BYTES && output["switches"].as_u64().unwrap_or(0) >= 9,
            "Incomplete handoff check."
        );
        Ok((verified, output))
    })();
    let (kit, output) = match attempt {
        Ok(value) => value,
        Err(e) => {
            receipt.failed = true;
            receipt.save()?;
            return Err(e);
        }
    };
    receipt.bytes = BYTES;
    receipt.switches = output["switches"].as_u64().unwrap();
    receipt.completed = 5;
    receipt.save()?;
    automatic::recheck(true)?;
    let mut summary = receipt.summary(false);
    summary["revision"] = kit["revision"].clone();
    summary["manifest_sha256"] = kit["manifest_sha256"].clone();
    summary["test"] = json!(if cfg!(windows) {
        "windows-live"
    } else {
        "linux-arena"
    });
    Ok(summary)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn desktop_default_matches_lean() {
        if env::var_os("VRAMSHIFT_TEST_LEAN").is_none() {
            return;
        }
        let reference = Command::new("lake")
            .current_dir(Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap())
            .args([
                "env",
                "lean",
                "-DwarningAsError=true",
                "--run",
                "tests/Setup.lean",
            ])
            .output()
            .unwrap();
        assert!(reference.status.success(), "{:?}", reference);
        let dir = tempfile::tempdir().unwrap();
        let opted_out = dir.path().join("disabled");
        let mut results = String::new();
        for i in 0..64 {
            let receipt = Receipt {
                fingerprint: String::new(),
                pid: 0,
                started: 0,
                seconds: 0,
                failed: i & 2 != 0,
                completed: if i & 8 != 0 { 5 } else { 4 },
                bytes: if i & 16 != 0 { BYTES } else { BYTES - 1 },
                switches: if i & 32 != 0 { 9 } else { 8 },
            };
            let matching = (i & 1 != 0).then(|| receipt.summary(false));
            if i & 4 != 0 {
                fs::write(&opted_out, b"1").unwrap();
            } else if opted_out.exists() {
                fs::remove_file(&opted_out).unwrap();
            }
            let activate =
                verify_pass(matching).is_ok() && !automatic::has_preference(dir.path()).unwrap();
            results.push(if activate { '1' } else { '0' });
        }
        assert_eq!(results.as_bytes(), reference.stdout);
    }

    #[test]
    fn interruption_or_incomplete_readback_cannot_pass() {
        let mut r = Receipt {
            fingerprint: "private".into(),
            pid: 123,
            started: 10,
            completed: 4,
            failed: false,
            seconds: 0,
            switches: 11,
            bytes: BYTES,
        };
        assert_eq!(r.summary(true)["status"], "running");
        assert_eq!(r.summary(false)["status"], "interrupted");
        r.completed = 5;
        assert_eq!(r.summary(false)["status"], "passed");
        assert!(r.summary(false).get("pid").is_none());
        assert!(!r.summary(false).to_string().contains("private"));
        r.bytes -= 1;
        assert_ne!(r.summary(false)["status"], "passed");
        r.failed = true;
        assert_eq!(r.summary(false)["status"], "failed");
    }
}
