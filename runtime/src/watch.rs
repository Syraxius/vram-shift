//! One blocking tool call for the agent host. No lease, inference request, or catalog lock.
use super::*;
use std::sync::mpsc;

fn outcome(history: &V, prompt: &str) -> Result<Option<&'static str>> {
    let jobs = history.as_object().context("Invalid ComfyUI history.")?;
    let Some(job) = jobs.get(prompt) else {
        return Ok(None);
    };
    let status = &job["status"];
    match status["status_str"].as_str() {
        Some("success") if status["completed"] == true => Ok(Some("completed")),
        Some("error" | "failed" | "interrupted") => Ok(Some("failed")),
        _ => bail!("Unknown ComfyUI job status."),
    }
}

fn target(state: &V, id: &str, instance: &str) -> Result<(u32, u16, bool)> {
    let live = state["instances"]
        .as_object()
        .and_then(|m| m.values().find(|r| r["row"] == id))
        .context("Watched app is no longer running.")?;
    ensure!(
        live["adapter"] == "comfy",
        "Expected a managed ComfyUI instance."
    );
    ensure!(
        cli::instance_id(live).as_deref() == Some(instance),
        "Watched instance changed."
    );
    let pid = live["pid"]
        .as_u64()
        .and_then(|n| u32::try_from(n).ok())
        .context("Missing process.")?;
    let port = live["binding"]
        .as_str()
        .and_then(|s| s.strip_prefix("port"))
        .and_then(|s| s.parse::<u16>().ok())
        .filter(|p| *p != 0)
        .context("Missing local port.")?;
    Ok((pid, port, live["gpu"] == "Parked"))
}

fn wait(
    seconds: u64,
    check: impl Fn() -> Result<Option<&'static str>> + Send + 'static,
) -> Result<&'static str> {
    ensure!(
        (1..=86400).contains(&seconds),
        "Use a timeout of 1 to 86400 seconds."
    );
    // Bound the whole CLI invocation even when the HTTP server stops replying.
    let (send, recv) = mpsc::channel();
    let end = Instant::now() + Duration::from_secs(seconds);
    std::thread::spawn(move || {
        while Instant::now() < end {
            match check() {
                Ok(None) => std::thread::sleep(Duration::from_secs(2)),
                terminal => {
                    let _ = send.send(terminal);
                    return;
                }
            }
        }
    });
    match recv.recv_timeout(end.saturating_duration_since(Instant::now())) {
        Ok(result) => result?.context("Missing event."),
        Err(mpsc::RecvTimeoutError::Timeout) => Ok("timeout"),
        Err(_) if Instant::now() >= end => Ok("timeout"),
        Err(_) => bail!("Watcher stopped unexpectedly."),
    }
}

pub fn run(args: &[String]) -> Result<V> {
    let [id, flag, instance, job, prompt, limit, seconds] = args else {
        bail!("Expected watch ID --instance INSTANCE --prompt PROMPT_ID --timeout SECONDS.");
    };
    ensure!(
        flag == "--instance" && job == "--prompt" && limit == "--timeout",
        "Invalid watch options."
    );
    ensure!(
        catalog::valid_id(id)
            && instance.len() == 64
            && instance.bytes().all(|b| b.is_ascii_hexdigit()),
        "Invalid row or instance."
    );
    ensure!(
        (1..=128).contains(&prompt.len())
            && prompt
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_')),
        "Invalid prompt ID."
    );
    // Reject a bad identity at entry. A disappearance after binding has
    // a different meaning: the job outcome is now unknown.
    let bound_to = target(&session::snapshot()?, id, instance)?;
    let (row, token, key) = (id.clone(), instance.clone(), prompt.clone());
    let event = wait(seconds.parse().context("Invalid timeout.")?, move || {
        let state = session::snapshot()?;
        let scope = format!("app:{row}");
        if state["recovery"]["active"][&scope]["phase"] == "intervention" {
            return Ok(Some("unconfirmed"));
        }
        let Ok((pid, port, parked)) = target(&state, &row, &token) else {
            return Ok(Some("unconfirmed"));
        };
        if (pid, port) != (bound_to.0, bound_to.1) {
            return Ok(Some("unconfirmed"));
        }
        // On Linux even a health check can cause the parked renderer to reclaim the GPU.
        if cfg!(unix) && parked {
            return Ok(None);
        }
        let reply = server::Server::history(pid, port, &key);
        let after = session::snapshot()?;
        if after["recovery"]["active"][&scope]["phase"] == "intervention"
            || !matches!(target(&after,&row,&token), Ok((p,b,_)) if (p,b)==(pid,port))
        {
            return Ok(Some("unconfirmed"));
        }
        outcome(&reply?, &key)
    })?;
    Ok(json!({"event":event,"id":id,"instance_id":instance,"prompt_id":prompt}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_the_requested_job_can_finish_a_wait() {
        let mut history = json!({"other":{"status":{"status_str":"success","completed":true}}});
        assert_eq!(outcome(&history, "mine").unwrap(), None);
        history["mine"] = json!({"status":{"status_str":"success","completed":true}});
        assert_eq!(outcome(&history, "mine").unwrap(), Some("completed"));
        history["mine"]["status"]["completed"] = json!(false);
        assert!(outcome(&history, "mine").is_err());
        history["mine"]["status"]["status_str"] = json!("error");
        assert_eq!(outcome(&history, "mine").unwrap(), Some("failed"));
        assert!(outcome(&V::Null, "mine").is_err());
    }
    #[test]
    fn watch_is_bound_to_a_live_comfy_instance() {
        let mut state = json!({"instances":{"port8188":{"row":"r","adapter":"comfy","binding":"port8188","pid":4,"token":"a","gpu":"Parked"}}});
        assert_eq!(target(&state, "r", &sha(b"a")).unwrap(), (4, 8188, true));
        assert!(target(&state, "r", &sha(b"b")).is_err());
        assert!(target(&state, "s", &sha(b"a")).is_err());
        state["instances"]["port8188"]["adapter"] = json!("llama");
        assert!(target(&state, "r", &sha(b"a")).is_err());
    }
    #[test]
    fn deadline_includes_a_blocked_server() {
        assert!(wait(0, || Ok(None)).is_err());
        assert_eq!(wait(2, || Ok(Some("failed"))).unwrap(), "failed");
        assert_eq!(
            wait(1, || {
                std::thread::sleep(Duration::from_secs(3));
                Ok(Some("completed"))
            })
            .unwrap(),
            "timeout"
        );
    }
}
