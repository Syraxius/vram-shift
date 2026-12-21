use super::*;
use catalog::{normalize, App};
#[test]
fn clean_profiles_use_the_product_name_and_upgrades_keep_their_catalog() {
    let root = tempfile::tempdir().unwrap();
    for (name, legacy) in [("VRAMShift", "NVSwitchboard"), ("vramshift", "nvsb")] {
        let base = root.path().join(legacy);
        assert_eq!(profile_dir(&base, name, legacy).unwrap(), base.join(name));
        fs::create_dir_all(base.join(legacy)).unwrap();
        assert_eq!(profile_dir(&base, name, legacy).unwrap(), base.join(legacy));
    }
}

fn row() -> App {
    normalize(
        serde_json::from_value(
            json!({"Name":"A","File":"example","Folder":"example","Id":"fixture"}),
        )
        .unwrap(),
    )
    .unwrap()
}

#[test]
fn xml_migrates_once_and_preserves_bytes() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("apps.xml");
    let xml="<ArrayOfPreset><Preset><Id>a</Id><Name>A &amp; B</Name><File>app</File><Folder>dir</Folder><Arguments/></Preset></ArrayOfPreset>";
    fs::write(&path, xml).unwrap();
    assert!(catalog::load(dir.path(), false).is_err());
    let rows = catalog::load(dir.path(), true).unwrap();
    assert_eq!(rows[0]["Name"], "A & B");
    assert_eq!(rows[0]["Arguments"], "");
    assert_eq!(fs::read_to_string(&path).unwrap(), xml);
    fs::write(&path, "invalid").unwrap();
    assert_eq!(catalog::load(dir.path(), false).unwrap(), rows);
}
#[test]
fn invalid_configuration_does_not_overwrite() {
    let dir = tempfile::tempdir().unwrap();
    catalog::save(dir.path(), &[row()]).unwrap();
    assert!(catalog::save(dir.path(), &[row(), row()]).is_err());
    let mut invalid = row();
    invalid.insert("Unknown".into(), "value".into());
    assert!(catalog::save(dir.path(), &[invalid]).is_err());
    assert_eq!(catalog::load(dir.path(), true).unwrap(), [row()]);
}
#[test]
fn rejects_duplicate_xml_keys_and_future_schemas() {
    let dir = tempfile::tempdir().unwrap();
    fs::write(
        dir.path().join("apps.xml"),
        "<ArrayOfPreset><Preset><Id>a</Id><Id>b</Id></Preset></ArrayOfPreset>",
    )
    .unwrap();
    assert!(catalog::load(dir.path(), true).is_err());
    let path = dir.path().join("apps.v1.json");
    assert!(!path.exists());
    let future = r#"{"schema":2,"apps":[]}"#;
    fs::write(&path, future).unwrap();
    assert!(catalog::load(dir.path(), true).is_err());
    assert_eq!(fs::read_to_string(path).unwrap(), future);
}
#[test]
fn port_comes_from_arguments() {
    let mut a = row();
    a.insert("Url".into(), "http://localhost:8888".into());
    assert_eq!(catalog::binding(&a).unwrap(), "fixture");
    for s in ["--port=2345", "--port 2345 -n 1", r#"arg --port "2345""#] {
        a.insert("Arguments".into(), s.into());
        assert_eq!(catalog::binding(&a).unwrap(), "port2345");
    }
    for s in ["--port 0", "--port 65536"] {
        a.insert("Arguments".into(), s.into());
        assert!(catalog::binding(&a).is_err());
    }
}
#[test]
fn reserved_variables_and_inline_secrets() {
    let mut a = row();
    for s in [
        "CUDA_INJECTION64_PATH=bad",
        "nvsb_write=0",
        "LD_PRELOAD=a",
        "API_TOKEN=bad",
        "PASSWORD=a",
        "1=2",
        "X",
    ] {
        a.insert("Variables".into(), s.into());
        assert!(catalog::env_vars(&a, false).is_err());
    }
    a.insert("Variables".into(), "LLAMA_API_KEY=@file:missing".into());
    assert!(catalog::env_vars(&a, false).is_ok());
    assert!(catalog::env_vars(&a, true).is_err());
}
#[test]
fn file_variables_expand_only_for_launch() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("secret");
    let mut a = row();
    a.insert(
        "Variables".into(),
        format!("API_KEY=@file:{}", path.display()),
    );
    let rev = catalog::revision(&[a.clone()]);
    fs::write(&path, " value\n").unwrap();
    assert_eq!(catalog::env_vars(&a, true).unwrap()["API_KEY"], "value");
    assert_eq!(catalog::revision(&[a]), rev)
}
#[test]
fn rejects_untrusted_paths_and_budgets() {
    for (key, value) in [
        ("Id", "../abc"),
        ("Id", ""),
        ("Name", " "),
        ("Adapter", "shell"),
        ("Rank", "4"),
        ("Url", "file:///x"),
        ("Url", "http://x:y@localhost"),
        ("BudgetMiB", "255"),
        ("BudgetMiB", "20481"),
        ("Standalone", "1"),
        ("Arguments", "a\nb"),
    ] {
        let mut a = row();
        a.insert(key.into(), value.into());
        assert!(normalize(a).is_err(), "{key}");
    }
}
#[test]
fn report_creation_never_overwrites() {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path().join("report");
    private_file(&p, &json!(true)).unwrap();
    assert!(private_file(&p, &json!(false)).is_err());
    assert_eq!(read_json(&p).unwrap(), true);
    assert!(bounded(vec![0; LIMIT + 1].as_slice()).is_err());
}
#[test]
fn cli_guards_are_required() {
    for command in [
        "stop app",
        "start app",
        "remove app",
        "stop app --token a --instance b",
        "stop app --pid 1",
        "get app --out x",
    ] {
        assert!(cli::parse(
            &command
                .split_whitespace()
                .map(String::from)
                .collect::<Vec<_>>()
        )
        .is_err());
    }
}
#[test]
fn changed_manifest_entry_is_rejected() {
    let dir = tempfile::tempdir().unwrap();
    let p = dir.path();
    let f = p.join("payload");
    fs::write(&f, "ok").unwrap();
    let manifest = p.join("manifest.json");
    fs::write(
        &manifest,
        json!({"schema":1,"files":{"payload":sha(b"ok")}}).to_string(),
    )
    .unwrap();
    assert!(kit::inventory(p).is_ok());
    fs::write(&f, "changed").unwrap();
    assert!(kit::inventory(p).is_err());
    fs::write(
        &manifest,
        json!({"schema":1,"files":{"../payload":sha(b"ok")}}).to_string(),
    )
    .unwrap();
    assert!(kit::inventory(p).is_err());
}

#[test]
#[cfg(unix)]
fn lean_recovery_preserves_authorized_phase() -> Result<()> {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../.lake/build/bin/vramshift-policy");
    if !path.is_file() && env::var_os("VRAMSHIFT_TEST_LEAN").is_none() {
        return Ok(());
    }
    let mut p = policy::Policy::at(path)?;
    p.claim(3)?;
    assert!(p.permit("pause", 3).is_err());
    p.permit("restore", 3)?;
    p.ack("restored", 3)?;
    p.opened(3)?;
    assert!(p.opened(3).is_err());
    p.restart_test()?;
    p.permit("status", 3)?;
    p.ack("pause", 3)?;
    p.ack("drained", 3)?;
    p.restart_test()?;
    p.permit("copy", 3)?;
    assert!(p.permit("open", 3).is_err());
    p.ack("copied", 3)?;
    p.permit("unmap", 3)?;
    p.ack("parked", 3)?;
    p.claim(2)?;
    p.ack("rollback", 2)?;
    p.restart_test()?;
    p.claim(1)?;
    assert_eq!((p.epoch, p.restarts), (3, 3));
    assert!(p.ack("restored", 3).is_err());
    p.ack("departed", 1)
}

#[test]
fn linux_preemption_is_specific_to_shared_comfy_and_does_not_migrate_defaults() {
    let original = row();
    let mut a = original.clone();
    a.insert("LinuxPreempt".into(), "false".into());
    assert_eq!(normalize(a.clone()).unwrap(), original);
    a.insert("LinuxPreempt".into(), "true".into());
    assert!(normalize(a.clone()).is_err());
    a.insert("Adapter".into(), "comfy".into());
    assert_eq!(normalize(a.clone()).is_ok(), cfg!(target_os = "linux"));
    a.insert("Standalone".into(), "true".into());
    assert!(normalize(a.clone()).is_err());
    a.insert("Standalone".into(), "false".into());
    a.insert("LinuxPreempt".into(), "yes".into());
    assert!(normalize(a).is_err());
}
