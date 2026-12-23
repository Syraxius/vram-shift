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
fn integrity_changes_require_explicit_literal_flags() {
    assert_eq!(catalog::transfer_flags("zero,split,overlap").unwrap(), 50);
    assert_eq!(catalog::transfer_flags("delta,gpu-check").unwrap(), 12);
    assert_eq!(
        catalog::transfer_flags("zero,split,overlap,stream").unwrap(),
        114
    );
    assert!(catalog::transfer_flags("stream,stream").is_err());
    assert_eq!(catalog::transfer_flags("zero,stream,batch").unwrap(), 322);
    assert_eq!(
        catalog::transfer_flags("delta,gpu-check,stream,batch").unwrap(),
        332
    );
    for flags in [
        "batch",
        "batch,stream",
        "batch,zero",
        "batch,remote",
        "batch,stream,zero,batch",
    ] {
        assert!(catalog::transfer_flags(flags).is_err());
    }
    assert_eq!(catalog::transfer_flags("compact").unwrap(), 512);
    assert_eq!(catalog::transfer_flags("stream,compact").unwrap(), 576);
    assert!(catalog::transfer_flags("compact,compact").is_err());
    assert!(catalog::transfer_flags("remote,compact").is_err());
    assert_eq!(catalog::transfer_flags("remote").unwrap(), 128);
    assert!(catalog::transfer_flags("remote,stream").is_err());
    assert!(catalog::transfer_flags("gpu-check,remote").is_err());
    for value in [
        "inspect,delta",
        "gpu-check,inspect",
        "inspect,zero",
        "zero,zero",
        "all",
        "$FLAG",
        "",
        "@file:test",
    ] {
        assert!(catalog::transfer_flags(value).is_err());
    }
    let mut r = row();
    r.insert(
        "Variables".into(),
        "VRAMSHIFT_TRANSFER=zero\nvramshift_transfer=delta".into(),
    );
    assert!(catalog::env_vars(&r, false).is_err());
}

#[test]
fn host_extension_requires_explicit_and_bounded_remote_mode() {
    let mut r = row();
    for amount in [
        "0",
        "3",
        "16386",
        "@file:secret",
        "$VALUE",
        "-2",
        "1024\nVRAMSHIFT_HOST_MIB=1024",
    ] {
        r.insert(
            "Variables".into(),
            format!("VRAMSHIFT_TRANSFER=remote\nVRAMSHIFT_HOST_MIB={amount}"),
        );
        assert!(catalog::env_vars(&r, false).is_err());
    }
    r.insert("Variables".into(), "VRAMSHIFT_HOST_MIB=128".into());
    assert!(catalog::env_vars(&r, false).is_err());
    r.insert(
        "Variables".into(),
        "VRAMSHIFT_HOST_MIB=128\nVRAMSHIFT_TRANSFER=remote".into(),
    );
    assert_eq!(
        catalog::env_vars(&r, false).unwrap()["VRAMSHIFT_HOST_MIB"],
        "128"
    );
}

#[test]
fn file_backing_requires_one_explicit_local_source() {
    let mut r = row();
    let source = r"VRAMSHIFT_BACKING_FILE=D:\weights\model.gguf";
    for bad in [
        r"VRAMSHIFT_BACKING_FILE=\\server\model",
        r"VRAMSHIFT_BACKING_FILE=@file:D:\secret",
        r"VRAMSHIFT_BACKING_FILE=..\weights",
        r"VRAMSHIFT_BACKING_FILE=D:\example:stream",
        "VRAMSHIFT_BACKING_FREE_MIB=100",
    ] {
        r.insert("Variables".into(), bad.into());
        assert!(catalog::env_vars(&r, false).is_err());
    }
    for other in [
        source,
        "VRAMSHIFT_BACKING_FREE_MIB=0",
        "VRAMSHIFT_TRANSFER=inspect",
        "VRAMSHIFT_TRANSFER=remote",
    ] {
        r.insert("Variables".into(), format!("{source}\n{other}"));
        assert!(catalog::env_vars(&r, false).is_err());
    }
    r.insert(
        "Variables".into(),
        format!("{source}\nVRAMSHIFT_BACKING_FREE_MIB=4096"),
    );
    assert_eq!(
        catalog::env_vars(&r, false).unwrap()["VRAMSHIFT_BACKING_FREE_MIB"],
        "4096"
    );
}

#[cfg(target_os = "linux")]
#[test]
fn stream_checkpoint_requires_explicit_linux_opt_in() {
    let mut r = row();
    r.insert("File".into(), "/bin/true".into());
    r.insert("Folder".into(), "/tmp".into());
    r.insert("Adapter".into(), "llama".into());
    r.insert("Arguments".into(), "--port 9991".into());
    r.insert("Standalone".into(), "false".into());
    let stream = "VRAMSHIFT_CHECKPOINT=stream";
    let file = "VRAMSHIFT_BACKING_FILE=/models/weights.gguf";
    for rejected in [
        file.to_owned(),
        format!("{stream}\n{stream}"),
        format!("{stream}\nVRAMSHIFT_TRANSFER=delta"),
        "VRAMSHIFT_CHECKPOINT=auto".to_owned(),
    ] {
        r.insert("Variables".into(), rejected);
        assert!(catalog::validate(&r, true).is_err());
    }
    r.insert("Variables".into(), format!("{stream}\n{file}"));
    catalog::validate(&r, true).unwrap();
    r.insert("Standalone".into(), "true".into());
    assert!(catalog::validate(&r, true).is_err());
}

#[test]
fn adaptive_settings_need_individual_opt_in() {
    let mut r = row();
    let peak = "VRAMSHIFT_WORKING_SET_MIB=3200";
    let alloc = "VRAMSHIFT_ALLOCATOR=managed";
    r.insert("Standalone".into(), "false".into());
    r.insert("BudgetMiB".into(), "3200".into());
    for bad in [
        alloc.to_string(),
        format!("{peak}\n{peak}"),
        "VRAMSHIFT_WORKING_SET_MIB=255".into(),
        "VRAMSHIFT_WORKING_SET_MIB=20481".into(),
    ] {
        r.insert("Variables".into(), bad);
        assert!(catalog::env_vars(&r, false).is_err());
    }
    r.insert("Variables".into(), peak.into());
    for expand in [true, false] {
        assert_eq!(
            catalog::env_vars(&r, expand).unwrap()["VRAMSHIFT_WORKING_SET_MIB"],
            "3200"
        );
    }
    r.insert("BudgetMiB".into(), "0".into());
    assert_eq!(catalog::env_vars(&r, false).is_err(), cfg!(windows));
    r.insert("Standalone".into(), "true".into());
    assert!(catalog::env_vars(&r, false).is_err());
    r.insert("Variables".into(), alloc.into());
    assert_eq!(
        catalog::env_vars(&r, false).is_ok(),
        cfg!(target_os = "linux")
    );
    r.insert("Variables".into(), format!("{alloc}\n{alloc}"));
    assert!(catalog::env_vars(&r, false).is_err());
}

#[cfg(target_os = "linux")]
#[test]
fn managed_handoff_is_opt_in_and_never_mixed_with_checkpoint() {
    let mut r = row();
    for (k, v) in [
        ("File", "/bin/true"),
        ("Folder", "/tmp"),
        ("Adapter", "llama"),
        ("Arguments", "--port 9991"),
        ("Standalone", "false"),
    ] {
        r.insert(k.into(), v.into());
    }
    let mode = "VRAMSHIFT_CHECKPOINT=managed";
    let enabled = "GGML_CUDA_ENABLE_UNIFIED_MEMORY=1";
    for text in [mode.to_owned(), format!("{mode}\n{enabled}")] {
        r.insert("Variables".into(), text);
        catalog::validate(&r, true).unwrap();
    }
    for text in [
        format!("{mode}\nVRAMSHIFT_BACKING_FILE=/tmp/example"),
        format!("{mode}\n{mode}"),
        format!("{mode}\nVRAMSHIFT_CHECKPOINT=stream"),
        enabled.into(),
        format!("{mode}\nGGML_CUDA_ENABLE_UNIFIED_MEMORY=0"),
    ] {
        r.insert("Variables".into(), text);
        assert!(catalog::validate(&r, true).is_err());
    }
    r.insert("Variables".into(), mode.into());
    r.insert("Adapter".into(), "comfy".into());
    assert!(catalog::validate(&r, true).is_err());
    r.insert("Adapter".into(), "llama".into());
    r.insert("Standalone".into(), "true".into());
    assert!(catalog::validate(&r, true).is_err());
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
    assert_eq!(p.call("expert-fit 40 25200 19474")?, "19");
    assert_eq!(p.call("expert-fit 40 25200 12600")?, "0");
    assert_eq!(p.call("expert-fit 40 25200 25200")?, "0");
    assert_eq!(p.call("prefer-profile 300 285 3 2 0 0")?, "yes");
    for request in [
        "300 286 3 2 0 0",
        "300 200 3 1 0 0",
        "300 200 3 3 1 0",
        "300 200 3 2 0 1",
        "300 200 2 2 0 0",
        "300 0 3 3 0 0",
    ] {
        assert_eq!(p.call(&format!("prefer-profile {request}"))?, "no");
    }
    for request in 0..16 {
        for live in 0..16 {
            let expected = if request & live == 0 { request } else { 0 };
            assert_eq!(
                p.call(&format!("group {request} {live}"))?,
                expected.to_string()
            );
        }
    }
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
    p.permit("keep", 3)?;
    p.permit("spill", 3)?;
    assert_eq!(p.call("preload 23 12")?, "12");
    assert_eq!(p.call("preload 0 12")?, "0");
    assert_eq!(p.call("preload -1 12")?, "denied");
    assert_eq!(p.call("trim 1")?, "denied");
    assert!(p.permit("open", 3).is_err());
    p.ack("copied", 3)?;
    p.permit("unmap", 3)?;
    assert!(p.permit("spill", 3).is_err());
    p.ack("parked", 3)?;
    assert_eq!(p.call("trim 1")?, "ok");
    assert_eq!(p.call("trim 2")?, "denied");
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
