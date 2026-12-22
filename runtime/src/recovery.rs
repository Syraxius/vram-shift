//! Recovery is scoped to a row or a service. Only stable codes and public
//! row identifiers go into the event stream. Never log a command or a token.
use super::*;

pub fn event(state: &mut V, scope: &str, code: &str, phase: &str) {
    let r = &mut state["recovery"];
    if !r.is_object() {
        *r = json!({"blocked":false,"live_pids":[],"events":[],"active":{},"sequence":0});
    }
    if r["active"][scope]["code"] == code && r["active"][scope]["phase"] == phase {
        return;
    }
    let seq = r["sequence"].as_u64().unwrap_or(0).saturating_add(1);
    let entry = json!({"sequence":seq,"scope":scope,"code":code,"phase":phase});
    r["sequence"] = json!(seq);
    if phase == "recovered" {
        r["active"].as_object_mut().unwrap().remove(scope);
    } else if phase != "notice" {
        r["active"][scope] = entry.clone();
    }
    let log = r["events"].as_array_mut().unwrap();
    log.push(entry);
    log.drain(..log.len().saturating_sub(32));
}

pub fn resolved(state: &mut V, scope: &str, code: &str) {
    if state["recovery"]["active"][scope].is_object() {
        event(state, scope, code, "recovered");
    }
}

pub fn worker(state: &mut V, key: &str, code: &str, phase: &str) {
    if let Some(id) = state["instances"][key]["row"].as_str().map(str::to_owned) {
        event(state, &format!("app:{id}"), code, phase)
    }
}

pub fn cleared(state: &mut V, key: &str, code: &str) {
    if let Some(id) = state["instances"][key]["row"].as_str().map(str::to_owned) {
        resolved(state, &format!("app:{id}"), code)
    }
}

// A normal idle shutdown releases the profile lock. Keep only the public
// event journal so a later status call can explain a worker that vanished.
pub fn history() -> Option<V> {
    let mut r = read_json(&data().ok()?.join("recovery.json")).ok()?;
    let events = r["events"].as_array()?;
    if events.len() > 32 || r["sequence"].as_u64().is_none() || !r["active"].is_object() {
        return None;
    }
    r["active"]
        .as_object_mut()?
        .retain(|k, e| k.starts_with("app:") && e["phase"] == "intervention");
    r["blocked"] = json!(false);
    r["live_pids"] = json!([]);
    Some(r)
}

// Resume is an explicit app protocol. Never interpolate a path into a
// command, mutate a saved profile, or use an application file as a CUDA image.
pub fn checkpoint(path: &str, expected: &str) -> Result<V> {
    let file = Path::new(path);
    ensure!(
        file.is_absolute() && file.symlink_metadata()?.is_file(),
        "Choose a regular file by absolute path."
    );
    ensure!(
        expected.len() == 64 && expected.bytes().all(|c| c.is_ascii_hexdigit()),
        "Invalid checkpoint SHA-256."
    );
    let mut f = fs::File::open(file)?;
    let mut digest = Sha256::new();
    let mut buf = vec![0; 128 * 1024];
    let mut size = 0u64;
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        digest.update(&buf[..n]);
        size += n as u64;
    }
    let hash: String = digest
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    ensure!(
        size > 0 && hash.eq_ignore_ascii_case(expected),
        "Checkpoint is empty or its SHA-256 changed."
    );
    Ok(json!({"path":path,"digest":hash,"size":size}))
}
pub fn attach(a: &mut catalog::App, checkpoint: &V) -> Result<()> {
    // These fields are private to this launch, never accepted from a row.
    a.remove("ResumePath");
    a.remove("ResumeDigest");
    if checkpoint.is_null() {
        return Ok(());
    }
    ensure!(
        catalog::env_vars(a, false)?.contains_key("VRAMSHIFT_ACCEPT_CHECKPOINT"),
        "Enable VRAMSHIFT_ACCEPT_CHECKPOINT=1 only for a checkpoint-aware app."
    );
    let path = checkpoint["path"].as_str().context("Missing checkpoint.")?;
    let hash = checkpoint["digest"]
        .as_str()
        .context("Missing checkpoint digest.")?;
    let file = Path::new(path);
    let meta = file.symlink_metadata()?;
    ensure!(
        file.is_absolute()
            && meta.is_file()
            && meta.len() > 0
            && meta.len() == checkpoint["size"].as_u64().unwrap_or(0)
            && hash.len() == 64
            && hash.bytes().all(|c| c.is_ascii_hexdigit()),
        "Checkpoint changed. Verify again."
    );
    // The app verifies the digest on the bytes it consumes, including if
    // the file was replaced after the CLI completed its preflight.
    a.insert("ResumePath".into(), path.into());
    a.insert("ResumeDigest".into(), hash.into());
    Ok(())
}
pub fn app_environment(a: &catalog::App) -> catalog::App {
    let mut vars = catalog::App::new();
    if let (Some(path), Some(hash)) = (a.get("ResumePath"), a.get("ResumeDigest")) {
        vars.insert("VRAMSHIFT_RESUME_FILE".into(), path.clone());
        vars.insert("VRAMSHIFT_RESUME_SHA256".into(), hash.clone());
    }
    vars
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn events_are_bounded_and_independent() {
        let mut v = json!({});
        event(&mut v, "a", "pressure", "waiting");
        event(&mut v, "a", "pressure", "waiting");
        assert_eq!(v["recovery"]["sequence"], 1);
        for _ in 0..40 {
            event(&mut v, "b", "retry", "recovering");
            resolved(&mut v, "b", "resumed");
        }
        assert_eq!(v["recovery"]["events"].as_array().unwrap().len(), 32);
        assert_eq!(v["recovery"]["sequence"], 81);
        assert_eq!(v["recovery"]["active"]["a"]["code"], "pressure");
        assert!(v["recovery"]["active"]["b"].is_null());
    }
}
