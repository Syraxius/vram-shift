use super::*;
use catalog::{binding, get, normalize, port, revision, validate, App};

pub const HELP: &str = "vramshiftctl — VRAMShift Unified Memory local JSON controls
  status
  auto status
  auto setup
  auto enable [--session]
  auto disable
  auto ssh enable|disable (Linux, current user's Bash only)
  auto rule PROGRAM exclude|high|normal|low|default
  get ID [--output NEW_FILE]
  add FILE --revision REV
  update ID FILE --revision REV
  remove ID --revision REV
  preview FILE
  apply FILE --preview HASH
  start ID --revision REV [--pair FILE]
  resume ID --revision REV --checkpoint FILE --sha256 HASH
  stop ID (--instance INSTANCE | --token TOKEN)
  watch ID --instance INSTANCE --prompt PROMPT_ID --timeout SECONDS
  check-gpu
  tune balance FILE
  tune cpus COUNT LOGICAL_ID_LIST
  tune capacity (MODEL | COUNT UNIT_MIB) FIXED_MIB PEER_MIB
  tune inspect MODEL
  tune llama LOG (--model GGUF | --layers MOE_LAYER_COUNT)
  tune sweep LOG (--model GGUF | --layers MOE_LAYER_COUNT)
  tune compare FILE
  tune confirm FIRST SECOND
  tune pair-key FIRST_ID SECOND_ID
  tune pair FILE
  export-diagnostics
  check [--gpu] [--rounds N] [--report PATH]
Use - for stdin. Read the catalog revision and instance IDs from status.";

pub fn parse(args: &[String]) -> Result<V> {
    let a = args.iter().map(String::as_str).collect::<Vec<_>>();
    let mut v = json!({"op":a[0]});
    match a.as_slice() {
        ["status"] => (),
        ["export-diagnostics"] => v["op"] = json!("export"),
        ["check-gpu"] => v["op"] = json!("check_gpu"),
        ["get", id] => v["id"] = json!(id),
        ["get", id, "--output", path] => {
            v["id"] = json!(id);
            v["output"] = json!(path)
        }
        ["add", path, "--revision", rev] => {
            v["apps"] = json!([read_json(path.as_ref())?]);
            v["revision"] = json!(rev)
        }
        ["update", id, path, "--revision", rev] => {
            v["id"] = json!(id);
            v["app"] = read_json(path.as_ref())?;
            v["revision"] = json!(rev)
        }
        ["start", id, "--revision", rev, "--pair", path] => {
            let study = read_json(path.as_ref())?;
            ensure!(study.is_object(), "Expected a pair study.");
            v = json!({"op":"start","id":id,"revision":rev,"pair":study});
        }
        ["resume", id, "--revision", rev, "--checkpoint", path, "--sha256", expected] => {
            v = json!({"op":"start","id":id,"revision":rev,"checkpoint":recovery::checkpoint(path,expected)?});
        }
        ["remove" | "start", id, "--revision", rev] => {
            v["id"] = json!(id);
            v["revision"] = json!(rev)
        }
        ["stop", id, flag @ ("--token" | "--instance"), s] => {
            v["id"] = json!(id);
            v[&flag[2..]] = json!(s)
        }
        ["preview", path] => v["apps"] = read_json(path.as_ref())?,
        ["apply", path, "--preview", hash] => {
            v["apps"] = read_json(path.as_ref())?;
            v["preview"] = json!(hash)
        }
        _ => bail!("Invalid command or options. See vramshiftctl --help."),
    }
    Ok(v)
}
fn fold(s: &str) -> String {
    s.trim().to_lowercase().replace('ß', "ss").replace('ς', "σ")
}
fn fields(v: &V) -> Result<App> {
    serde_json::from_value(v.clone())
        .context("Supply an object of app settings with string values.")
}
fn configure(home: &Path, mut rows: Vec<App>, q: &V) -> Result<V> {
    let apps = q["apps"]
        .as_array()
        .context("Supply an array of app definitions.")?;
    ensure!(
        (1..=256).contains(&apps.len()),
        "Expected 1–256 definitions."
    );
    let candidates = apps
        .iter()
        .map(|v| {
            let mut a = fields(v)?;
            ensure!(
                !a.is_empty() && !a.contains_key("Id"),
                "Supply app fields without Id."
            );
            a.insert("Id".into(), "pending".into());
            let a = normalize(a)?;
            validate(&a, true)?;
            Ok(a)
        })
        .collect::<Result<Vec<_>>>()?;
    let current = revision(&rows);
    let ticket = sha(format!("{}{}", current, revision(&candidates)).as_bytes());
    let applying = q["op"] != "preview";
    if q["op"] == "apply" {
        ensure!(
            q["preview"] == ticket,
            "Catalog or input changed. Preview again."
        )
    }
    let mut changes = vec![];
    for mut candidate in candidates {
        let key = fold(&candidate["Name"]);
        let mut matches = rows.iter().filter(|a| fold(&a["Name"]) == key);
        let (a, action) = if let Some(a) = matches.next() {
            candidate.insert("Id".into(), a["Id"].clone());
            ensure!(
                matches.next().is_none() && *a == candidate,
                "Name already used with different settings. Use update or choose another name."
            );
            (a, "keep")
        } else {
            candidate.insert("Id".into(), uid());
            rows.push(candidate);
            (rows.last().unwrap(), "add")
        };
        let p = port(a)?;
        let same = rows
            .iter()
            .filter(|r| r["Id"] != a["Id"] && p != 0 && port(r).ok() == Some(p))
            .map(|r| &r["Name"])
            .collect::<Vec<_>>();
        changes.push(json!({"name":a["Name"],"action":action,"adapter":a["Adapter"],"port":p,"shared":a["Standalone"]=="false","same_port":same,"id":(applying||action=="keep").then_some(&a["Id"])}));
    }
    ensure!(rows.len() <= 256, "Too many apps.");
    if applying && changes.iter().any(|c| c["action"] == "add") {
        catalog::save(home, &rows)?
    }
    Ok(
        json!({"changes":changes,"applied":applying,"preview":ticket,"revision":if applying{revision(&rows)}else{current}}),
    )
}
pub(crate) fn instance_id(live: &V) -> Option<String> {
    live["token"].as_str().map(|t| sha(t.as_bytes()))
}
fn list(rows: &[App], state: &V, desktop: bool) -> Result<V> {
    let mut result = vec![];
    let instances = state["instances"].as_object();
    let listeners = host::listeners()?;
    for a in rows {
        let p = port(a)?;
        let key = binding(a)?;
        let live = instances
            .and_then(|m| m.values().find(|i| i["row"] == a["Id"]))
            .unwrap_or(&V::Null);
        let busy = instances.is_some_and(|m| m.contains_key(&key)) || listeners.contains(&p);
        let status = if live.is_object() {
            live["gpu"].as_str().unwrap_or("Running")
        } else if busy {
            "Port in use"
        } else {
            "Stopped"
        };
        let owner = !live.is_null()
            && (state["owners"]
                .as_array()
                .is_some_and(|owners| owners.contains(&live["binding"]))
                || (state["owner"] == live["binding"] && !state["owner"].is_null()));
        result.push(if desktop {
            json!({"app":a,"port":p,"instance":live,"owner":owner,"status":status})
        } else {
            json!({
                "id":a["Id"], "name":a["Name"], "adapter":a["Adapter"],
                "rank":a["Rank"].parse::<u32>()?, "shared":a["Standalone"]=="false",
                "exclusive":a.contains_key("Exclusive"), "admission_mib": live["admission_mib"],
                "lane":live["lane"], "parked_bound_mib":live["parked_bound_mib"], "budget_mib":a["BudgetMiB"].parse::<u32>()?, "auto_pin":a["AutoPin"]=="true",
                "linux_preempt":a.contains_key("LinuxPreempt"), "managed_memory":live["managed_memory"]==true, "resume_pending":live["resume_pending"]==true,
                "port":p, "status":status, "pid":live["pid"], "owner":owner, "instance_id":instance_id(live),
                "accepts_checkpoint":catalog::env_vars(a,false).is_ok_and(|m|m.contains_key("VRAMSHIFT_ACCEPT_CHECKPOINT")),"guardian_pid":live["guardian_pid"], "gpu_uuids":live["gpu_uuids"], "tracked_mib":live["tracked"], "parked_mib":live["snapshot"],
                "host_budget_mib":live["host_budget_mib"], "host_used_bytes":live["host_used_bytes"],
                "file_backed_bytes":live["file_backed_bytes"], "kept_bytes":live["kept_bytes"], "last_kept_bytes":live["last_kept_bytes"],
                "prepared_bytes":live["prepared_bytes"], "reused_bytes":live["reused_bytes"]
            })
        });
    }
    let mut events = state["transfers"].as_array().cloned().unwrap_or_default();
    events.drain(..events.len().saturating_sub(32));
    let mut v = json!({"platform":host::OS,"revision":revision(rows),"rows":result,"device":host::device().unwrap_or(json!({})),"lab":host::lab()});
    v["gpu_check"] = json!(diagnostics::recent(&v["device"]));
    for key in ["recovery", "adaptive", "scheduler"] {
        if state[key].is_object() {
            v[key] = state[key].clone();
        }
    }
    if desktop {
        v["automatic"] = automatic::status().unwrap_or_else(|e| json!({"error":e.to_string()}));
        v["events"] = V::Array(events);
        v["warning"] = json!(state["warning"].as_str().unwrap_or_default());
        if cfg!(windows) {
            v["basaltHost"] = json!(root()?.join("experiment/basalt_host.py"));
        }
    } else {
        for event in &mut events {
            if let Some(event) = event.as_object_mut() {
                event.retain(|k, _| {
                    matches!(
                        k.as_str(),
                        "row"
                            | "action"
                            | "kind"
                            | "ms"
                            | "mib"
                            | "bytes"
                            | "sequence"
                            | "managed_memory"
                            | "logical_bytes"
                            | "fill_bytes"
                            | "compared_bytes"
                            | "unchanged_bytes"
                            | "zero_bytes"
                            | "delta_bytes"
                            | "preloaded_bytes"
                            | "gpu_checked_bytes"
                            | "readback_bytes"
                            | "file_bytes"
                    )
                });
            }
        }
        v["transfers"] = V::Array(events);
        if let Some(lab) = v["lab"].as_object_mut() {
            lab.retain(|k, _| {
                matches!(
                    k.as_str(),
                    "state" | "done" | "total" | "failed" | "stopping"
                )
            });
        }
    }
    Ok(v)
}
// The tray only needs live processes. Never open, create or migrate the CLI
// catalog while polling the dashboard or running first-launch diagnostics.
fn dashboard() -> Result<V> {
    let state = session::snapshot()?;
    let mut pids = serde_json::Map::new();
    if let Some(instances) = state["instances"].as_object() {
        for instance in instances.values() {
            if let (Some(row), Some(pid)) = (instance["row"].as_str(), instance["pid"].as_u64()) {
                pids.insert(row.to_owned(), json!(pid));
            }
        }
    }
    let device = host::device().unwrap_or(json!({}));
    let automatic = automatic::status().unwrap_or_else(|e| json!({"error":e.to_string()}));
    let events = state["transfers"]
        .as_array()
        .map_or(&[][..], |s| &s[s.len().saturating_sub(32)..]);
    Ok(json!({
        "platform":host::OS, "device":device, "automatic":automatic,
        "gpu_check":diagnostics::recent(&device), "lab":host::lab(), "active_pids":pids,
        "events":events, "warning":state["warning"].as_str().unwrap_or_default(),
        "recovery":state["recovery"]
    }))
}

pub fn dispatch(q: V, desktop: bool) -> Result<V> {
    let op = q["op"].as_str().context("Missing operation.")?;
    match op {
        "dashboard" if desktop => return dashboard(),
        "check_gpu" => return diagnostics::run(desktop && q["first_use"] == true),
        "export" => return host::export(&session::snapshot()?),
        _ => (),
    }
    let id = q["id"].as_str().unwrap_or_default();
    let home = data()?;
    // Serialize catalog mutations with starts. Never wait for a supervisor
    // response with catalog.lock held, since it revalidates the revision.
    let _write = if matches!(op, "add" | "apply" | "update" | "save" | "remove") {
        Some(lock("requests.lock")?)
    } else {
        None
    };
    let _guard = lock("catalog.lock")?;
    let mut rows = catalog::load(&home, !matches!(op, "add" | "apply" | "preview"))?;
    if matches!(op, "add" | "save" | "start" | "update" | "remove") {
        ensure!(
            q["revision"] == revision(&rows),
            "Catalog changed. Refresh status."
        );
    }
    if matches!(op, "add" | "preview" | "apply") {
        return configure(&home, rows, &q);
    }
    let state = session::snapshot()?;
    let instances = state["instances"].as_object().context("Invalid session")?;
    let live = instances.values().find(|x| x["row"] == id);
    match op {
        "list" | "status" => list(&rows, &state, desktop),
        "get" => {
            let mut a = get(&rows, id)?.clone();
            let result = list(&[a.clone()], &state, false)?;
            if let Some(p) = q["output"].as_str() {
                a.remove("Id");
                private_file(p.as_ref(), &json!(a))?;
            }
            Ok(json!({"row":result["rows"][0],"revision":revision(&rows)}))
        }
        "update" | "save" => {
            let patch = fields(&q["app"])?;
            let mut a = if op == "update" {
                ensure!(
                    !patch.is_empty() && !patch.contains_key("Id"),
                    "Supply a nonempty patch without Id."
                );
                get(&rows, id)?.clone()
            } else {
                App::new()
            };
            a.extend(patch.clone());
            a.insert("Id".into(), if id.is_empty() { uid() } else { id.into() });
            let a = normalize(a)?;
            ensure!(
                Path::new(&a["File"]).is_absolute() && Path::new(&a["Folder"]).is_absolute(),
                "Use absolute paths."
            );
            port(&a)?;
            if op == "update" {
                validate(&a, true)?;
                ensure!(
                    !rows
                        .iter()
                        .any(|r| r["Id"] != id && fold(&r["Name"]) == fold(&a["Name"])),
                    "Another app already has that name."
                );
            }
            if id.is_empty() {
                rows.push(a)
            } else {
                *rows
                    .iter_mut()
                    .find(|r| r["Id"] == id)
                    .context("App removed.")? = a;
            }
            catalog::save(&home, &rows)?;
            if desktop {
                Ok(json!(true))
            } else {
                Ok(json!({"id":id,"updated":patch.keys().collect::<Vec<_>>(),"next_launch":true}))
            }
        }
        "remove" => {
            get(&rows, id)?;
            ensure!(live.is_none(), "Stop this instance before removing it.");
            rows.retain(|r| r["Id"] != id);
            catalog::save(&home, &rows)?;
            if desktop {
                Ok(json!(true))
            } else {
                Ok(json!({"id":id,"removed":true}))
            }
        }
        "start" | "stop" => {
            let a = get(&rows, id)?;
            let mut request = json!({"op":op,"id":id,"revision":revision(&rows)});
            if op == "start" {
                validate(a, false)?;
                if !q["pair"].is_null() {
                    ensure!(
                        !desktop && q["checkpoint"].is_null() && a["Standalone"] == "false",
                        "Pair studies need a fresh shared launch."
                    );
                    ensure!(
                        serde_json::to_vec(&q["pair"])?.len() <= LIMIT / 2,
                        "Pair study is too large."
                    );
                    request["pair"] = q["pair"].clone();
                }
                if !q["checkpoint"].is_null() {
                    ensure!(
                        !desktop,
                        "Use the resume command with a verified checkpoint."
                    );
                    request["checkpoint"] = q["checkpoint"].clone();
                }
                if a["Standalone"] == "false" {
                    if catalog::env_vars(a, false)?.contains_key(groups::LANE) {
                        request["lanes"] = json!(true);
                    }
                    host::ensure_idle_lab()?;
                }
                ensure!(
                    live.is_none()
                        && !instances.contains_key(&binding(a)?)
                        && !host::listeners()?.contains(&port(a)?),
                    "App or port already in use."
                );
            } else {
                let instance = live.context("This instance has stopped.")?;
                let token = instance["token"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .context("Missing instance token.")?;
                ensure!(
                    q["token"] == token || q["instance"] == sha(token.as_bytes()),
                    "Instance changed. Refresh status."
                );
                request["token"] = json!(token);
            }
            drop(_guard);
            let result = session::request(&request)?;
            if op == "stop" || desktop {
                Ok(json!(true))
            } else {
                Ok(
                    json!({"id":id,"pid":result["pid"],"token":result["token"],"instance_id":instance_id(&result),"pair_mode":result["pair_mode"]}),
                )
            }
        }
        "stop_trial" => host::stop_trial(&q),
        _ => bail!("Unsupported operation."),
    }
}
