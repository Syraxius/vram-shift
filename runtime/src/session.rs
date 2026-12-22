//! One supervisor per user profile. Only the supervisor owns child handles.
//! Commands and replies use atomic renames in the user's private profile. The
//! nonce targets one supervisor lifetime and no child action is replayed.
use super::*;
use catalog::App;
use groups::Router as Engine;
use std::collections::BTreeMap;
use std::process::Child;
use std::thread::sleep;

pub fn log(path: impl AsRef<Path>) -> Result<fs::File> {
    Ok(fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)?)
}
pub fn legacy() -> Result<()> {
    let home = data()?;
    let path = home.join(if cfg!(windows) {
        "logs/nvsb-session.json"
    } else {
        "live.json"
    });
    if path.try_exists()? {
        let v = read_json(&path)?;
        if let Some(pid) = v["broker"].as_u64() {
            ensure!(
                host::started(pid as u32).is_none(),
                "An earlier controller is active. Finish that session first."
            )
        }
    }
    #[cfg(windows)]
    if home.join("logs").is_dir() {
        for f in fs::read_dir(home.join("logs"))?.flatten() {
            let s = f.file_name();
            let s = s.to_string_lossy();
            if s.starts_with("direct-") && s.ends_with(".json") {
                if let Some(pid) = read_json(&f.path())?["pid"].as_u64() {
                    ensure!(
                        host::started(pid as u32).is_none(),
                        "Stop standalone apps in the previous launcher first."
                    )
                }
            }
        }
    }
    Ok(())
}
// A lost supervisor cannot authenticate old control requests or reconstruct
// CUDA state. Preserve evidence of the loss and never adopt or kill a PID.
fn stranded(v: &V, started: impl Fn(u32) -> Option<u64>) -> V {
    let mut pending = Vec::new();
    let mut affected = 0;
    for w in v["instances"]
        .as_object()
        .into_iter()
        .flat_map(|m| m.values())
    {
        affected += 1;
        for (pid, stamp) in [("pid", "worker_created"), ("engine_pid", "engine_created")] {
            if let Some(id) = w[pid].as_u64().and_then(|n| u32::try_from(n).ok()) {
                if let Some(now) = started(id) {
                    if w[stamp].as_u64().is_none_or(|expected| expected == now) {
                        pending.push(id);
                    }
                }
            }
        }
    }
    pending.sort_unstable();
    pending.dedup();
    let mut empty = json!({"instances":{},"transfers":[]});
    if affected != 0 {
        empty["recovery"] =
            json!({"affected":affected, "live_pids":pending,"blocked":!pending.is_empty()});
        empty["warning"] = if pending.is_empty() {
            json!("Previous session ended unexpectedly. Check saved outputs before starting again. Jobs were not retried.")
        } else {
            json!(format!("Supervisor lost. Check previous processes {pending:?} and close them when safe before relaunching. No job was retried."))
        };
    }
    empty
}

pub(crate) fn can_restart(v: &V) -> Result<()> {
    ensure!(
        v["recovery"]["blocked"] != true,
        "Previous workers are still present. Check recovery.live_pids in status before restarting."
    );
    Ok(())
}

pub fn snapshot() -> Result<V> {
    let path = data()?.join("runtime.json");
    if path.try_exists()? {
        let v = read_json(&path)?;
        if let (Some(pid), Some(created)) = (v["pid"].as_u64(), v["created"].as_u64()) {
            if host::started(pid as u32) == Some(created) {
                return Ok(v);
            }
        }
        legacy()?;
        return Ok(stranded(&v, host::started));
    }
    legacy()?;
    Ok(json!({"instances":{},"transfers":[]}))
}
pub fn request(cmd: &V) -> Result<V> {
    let _serial = lock("requests.lock")?;
    let dir = data()?;
    let mut state = snapshot()?;
    if state["session"].is_null() {
        can_restart(&state)?;
        ensure!(cmd["op"] == "start", "Session ended. Refresh status.");
        let log = log(dir.join("runtime.log"))?;
        let mut launch = Command::new(env::current_exe()?);
        launch.current_dir(root()?);
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            launch.process_group(0);
        }
        let mut child = silent(launch.arg("--guardian"))
            .stdin(Stdio::null())
            .stdout(log.try_clone()?)
            .stderr(log)
            .spawn()?;
        for _ in 0..200 {
            sleep(Duration::from_millis(25));
            state = snapshot()?;
            if state["session"].is_string() {
                break;
            }
            ensure!(
                child.try_wait()?.is_none(),
                "Controller exited during startup."
            );
        }
    }
    let nonce = state["session"]
        .as_str()
        .context("Controller startup timed out.")?;
    let ticket = uid();
    let mut mail = cmd.clone();
    mail["session"] = json!(nonce);
    mail["ticket"] = json!(&ticket);
    let file = dir.join("request.json");
    let reply = dir.join("reply.json");
    ensure!(
        !file.try_exists()?,
        "Controller is processing another command."
    );
    catalog::atomic(&file, &serde_json::to_vec(&mail)?)?;
    let start = Instant::now();
    loop {
        if reply.try_exists()? {
            let v = read_json(&reply)?;
            if v["ticket"] == ticket {
                if let Some(s) = v["error"].as_str() {
                    bail!("{s}")
                }
                return Ok(v["result"].clone());
            }
        }
        ensure!(
            start.elapsed().as_secs() < 780,
            "Controller timed out. Refresh before retrying."
        );
        ensure!(
            snapshot()?["session"] == nonce,
            "Session changed. Refresh status."
        );
        sleep(Duration::from_millis(30));
    }
}
pub fn command(a: &App) -> Result<Command> {
    let mut cmd = Command::new(&a["File"]);
    #[cfg(unix)]
    {
        cmd.args(shlex::split(&a["Arguments"]).context("Unbalanced quotes in arguments.")?);
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.raw_arg(&a["Arguments"]);
    }
    let file = log(data()?.join(format!("{}.log", a["Id"])))?;
    cmd.current_dir(&a["Folder"])
        .envs(catalog::env_vars(a, true)?)
        .stdin(Stdio::null())
        .stdout(file.try_clone()?)
        .stderr(file);
    #[cfg(target_os = "linux")]
    if catalog::env_vars(a, false)?.contains_key("VRAMSHIFT_ALLOCATOR") {
        ensure!(
            env::var_os("LD_PRELOAD").is_none() && env::var_os("CUDA_INJECTION64_PATH").is_none(),
            "Remove other preload libraries."
        );
        let base = root()?;
        let library = base.join("build/allocator.so");
        let path = library.to_str().context("Invalid preload path.")?;
        ensure!(
            !path.contains([' ', ':', '\t', '\n'])
                && kit::inventory(&base)?.0["files"]["build/allocator.so"].is_string(),
            "Install the verified allocator kit in a path without spaces or colons."
        );
        cmd.env("LD_PRELOAD", path);
    }
    silent(&mut cmd);
    Ok(cmd)
}
pub struct Owned(pub Child);
impl Owned {
    pub fn close(&mut self) -> Result<()> {
        if self.0.try_wait()?.is_none() {
            self.0.kill()?;
            self.0.wait()?;
        }
        Ok(())
    }
}
impl Drop for Owned {
    fn drop(&mut self) {
        let _ = self.close();
    }
}
/// Preserve a monotone cursor when the public activity window drops old
/// records. The stack checker still verifies the server identities separately.
pub fn record_transfer(state: &mut V, mut event: V) {
    let events = state["transfers"].as_array_mut().unwrap();
    let seq = events
        .last()
        .and_then(|e| e["sequence"].as_u64())
        .unwrap_or(0);
    event["sequence"] = json!(seq.saturating_add(1));
    events.push(event);
    events.drain(..events.len().saturating_sub(64));
}

pub fn info(a: &App, pid: u32) -> Result<V> {
    let direct = a["Standalone"] == "true";
    Ok(
        json!({"row":a["Id"],"binding":catalog::binding(a)?,"pid":pid,"worker_created":host::started(pid),"token":uid(),"rank":a["Rank"].parse::<u8>()?,"adapter":if direct{"standalone"}else{&a["Adapter"]},"gpu":if direct{"Standalone"}else{"Starting"},"url":a["Url"],"copy":a["CopyUrl"]=="true"}),
    )
}
struct Supervisor {
    state: V,
    direct: BTreeMap<String, Owned>,
    engine: Engine,
}
impl Supervisor {
    fn apply(&mut self, q: &V) -> Result<V> {
        let id = q["id"].as_str().context("Missing row.")?;
        if q["op"] == "stop" {
            let (key, instance) = self.state["instances"]
                .as_object()
                .unwrap()
                .iter()
                .find(|(_, v)| v["row"] == id)
                .context("Instance no longer exists.")?;
            let key = key.clone();
            ensure!(
                q["token"].is_string() && instance["token"] == q["token"],
                "Stale stop request."
            );
            if let Some(c) = self.direct.get_mut(&key) {
                c.close()?;
                self.direct.remove(&key);
            } else {
                self.engine.stop(&key, &mut self.state)?;
            }
            self.state["instances"]
                .as_object_mut()
                .unwrap()
                .remove(&key);
            return Ok(json!(true));
        }
        ensure!(q["op"] == "start", "Invalid operation.");
        let a = {
            let _guard = lock("catalog.lock")?;
            let rows = catalog::load(&data()?, false)?;
            ensure!(
                q["revision"] == catalog::revision(&rows),
                "Settings changed. Refresh status."
            );
            catalog::get(&rows, id)?.clone()
        };
        catalog::validate(&a, false)?;
        let key = catalog::binding(&a)?;
        let live = self.state["instances"].as_object().unwrap();
        ensure!(
            !live.contains_key(&key)
                && !live.values().any(|i| i["row"] == id)
                && !host::listeners()?.contains(&catalog::port(&a)?),
            "App or port already in use."
        );
        let instance = if a["Standalone"] == "true" {
            let child = Owned(command(&a)?.spawn()?);
            let v = info(&a, child.0.id())?;
            self.direct.insert(key.clone(), child);
            v
        } else {
            host::ensure_idle_lab()?;
            self.engine.start(&a, &mut self.state)?
        };
        self.state["instances"][&key] = instance.clone();
        Ok(instance)
    }
    fn publish(&self) -> Result<()> {
        catalog::atomic(
            &data()?.join("runtime.json"),
            &serde_json::to_vec(&self.state)?,
        )
    }
}
pub fn serve() -> Result<()> {
    let home = data()?;
    let life = fs::OpenOptions::new()
        .read(true)
        .write(true)
        .truncate(false)
        .create(true)
        .open(home.join("guardian.lock"))?;
    life.try_lock().context("Another supervisor is running.")?;
    let previous = snapshot()?;
    ensure!(previous["session"].is_null(), "Active supervisor identity.");
    can_restart(&previous)?;
    let request = home.join("request.json");
    if request.exists() {
        fs::remove_file(&request)?;
    }
    let pid = std::process::id();
    let nonce = uid();
    let state = json!({"pid":pid,"session":nonce,"created":host::started(pid).context("Missing supervisor identity")?,"instances":{},"transfers":[],"owner":null,"warning":""});
    let mut s = Supervisor {
        state,
        direct: BTreeMap::new(),
        engine: Engine::default(),
    };
    s.publish()?;
    let mut idle = Instant::now();
    loop {
        let previous = s.state.clone();
        s.direct.retain(|key, c| {
            if matches!(c.0.try_wait(), Ok(Some(_))) {
                s.state["instances"].as_object_mut().unwrap().remove(key);
                false
            } else {
                true
            }
        });
        if let Err(e) = s.engine.tick(&mut s.state) {
            s.state["warning"] = json!(e.to_string());
        }
        if previous != s.state {
            s.publish()?
        }
        if request.try_exists()? {
            let q = read_json(&request)?;
            fs::remove_file(&request)?;
            if q["session"] == nonce {
                let result = s.apply(&q);
                s.publish()?;
                let response = match result {
                    Ok(r) => json!({"ticket":q["ticket"],"result":r}),
                    Err(e) => json!({"ticket":q["ticket"],"error":e.to_string()}),
                };
                catalog::atomic(&home.join("reply.json"), &serde_json::to_vec(&response)?)?;
            }
            idle = Instant::now()
        }
        if !s.state["instances"].as_object().unwrap().is_empty() {
            idle = Instant::now()
        }
        if idle.elapsed() > Duration::from_secs(4) {
            let guard = fs::OpenOptions::new()
                .write(true)
                .read(true)
                .open(home.join("requests.lock"))?;
            if guard.try_lock().is_ok() {
                fs::remove_file(home.join("runtime.json"))?;
                break;
            }
        }
        sleep(Duration::from_millis(15));
    }
    Ok(())
}

#[test]
fn lost_supervisor_rejects_live_worker_but_never_adopts_reused_pid() {
    let stale = json!({"session":"old","instances":{"one":{"pid":40,"worker_created":17,
        "engine_pid":50,"engine_created":18,"token":"private"}}});
    for id in [40, 50] {
        let state = stranded(&stale, |p| {
            (p == id).then_some(if id == 40 { 17 } else { 18 })
        });
        assert!(can_restart(&state).is_err());
        assert_eq!(state["instances"], json!({}));
        assert_eq!(state["recovery"]["live_pids"], json!([id]));
        assert!(!state.to_string().contains("private"));
    }
    let reused = stranded(&stale, |_| Some(19));
    assert!(can_restart(&reused).is_ok());
    assert_eq!(reused["recovery"]["affected"], 1);
    assert!(
        can_restart(&stranded(&json!({"instances":{"old":{"pid":40}}}), |_| {
            Some(1)
        }))
        .is_err()
    );
    assert!(stranded(&json!({}), |_| None)["recovery"].is_null());
}
