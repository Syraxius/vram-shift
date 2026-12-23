//! v1 is shared with the legacy launcher. A revision is the digest of Python's
//! sorted, ASCII-only JSON including its separators, not the on-disk bytes.
use crate::*;
use serde::Deserialize;
use std::collections::BTreeMap;
use std::io::Write;
use std::path::Path;

pub type App = BTreeMap<String, String>;
const DEFAULTS: [(&str, &str); 12] = [
    ("Name", ""),
    ("File", ""),
    ("Folder", ""),
    ("Rank", "2"),
    ("Adapter", "cuda"),
    ("Arguments", ""),
    ("Variables", ""),
    ("Url", ""),
    ("Standalone", "false"),
    ("AutoPin", "false"),
    ("BudgetMiB", "0"),
    ("CopyUrl", "false"),
];

pub fn revision(rows: &[App]) -> String {
    use std::fmt::Write;
    let mut text = String::from("[");
    for (i, row) in rows.iter().enumerate() {
        if i > 0 {
            text.push_str(", ")
        }
        text.push('{');
        for (j, (k, v)) in row.iter().enumerate() {
            if j > 0 {
                text.push_str(", ")
            }
            write!(text, "\"{k}\": ").unwrap();
            for code in serde_json::to_string(v).unwrap().encode_utf16() {
                if code < 127 {
                    text.push(code as u8 as char)
                } else {
                    write!(text, "\\u{code:04x}").unwrap()
                }
            }
        }
        text.push('}');
    }
    text.push(']');
    sha(text.as_bytes())
}

pub fn normalize(mut a: App) -> Result<App> {
    ensure!(
        a.keys().all(|k| k == "Id"
            || k == "Exclusive"
            || k == "LinuxPreempt"
            || DEFAULTS.iter().any(|(key, _)| key == k)),
        "Unknown field in app definition."
    );
    // Omit the default so existing catalog revisions remain valid.
    if let Some(value) = a.get("Exclusive") {
        ensure!(
            matches!(value.as_str(), "true" | "false"),
            "Use true or false for Exclusive."
        );
        if value == "false" {
            a.remove("Exclusive");
        }
    }
    if a.get("LinuxPreempt").is_some_and(|v| v == "false") {
        a.remove("LinuxPreempt");
    }
    for (key, val) in DEFAULTS {
        a.entry(key.to_string()).or_insert_with(|| val.into());
    }
    ensure!(
        a.get("Id").is_some_and(|id| valid_id(id)),
        "Invalid app ID."
    );
    ensure!(
        (1..=64).contains(&a["Name"].trim().chars().count())
            && a.iter()
                .all(|(k, v)| !v.contains('\0') && (k == "Variables" || !v.contains(['\r', '\n']))),
        "Use a name up to 64 characters and single-line arguments."
    );
    ensure!(
        matches!(a["Rank"].as_str(), "1" | "2" | "3")
            && matches!(a["Adapter"].as_str(), "llama" | "comfy" | "basalt" | "cuda"),
        "Invalid priority or integration."
    );
    ensure!(
        ["Standalone", "AutoPin", "CopyUrl"]
            .iter()
            .all(|k| matches!(a[*k].as_str(), "true" | "false")),
        "Invalid toggle."
    );
    ensure!(
        a["BudgetMiB"] == "0" || matches!(a["BudgetMiB"].parse::<u32>(), Ok(256..=20480)),
        "Choose Auto (0) or a budget of 256 to 20480 MiB."
    );
    if let Some(opt) = a.get("LinuxPreempt") {
        ensure!(
            opt == "true"
                && cfg!(target_os = "linux")
                && a["Adapter"] == "comfy"
                && a["Standalone"] == "false",
            "LinuxPreempt requires shared ComfyUI on Linux."
        );
    }
    if !a["Url"].is_empty() {
        let url = url::Url::parse(&a["Url"]).context("Invalid URL.")?;
        ensure!(
            matches!(url.scheme(), "http" | "https")
                && url.host().is_some()
                && url.username().is_empty()
                && url.password().is_none(),
            "Use an HTTP or HTTPS URL without credentials."
        );
    }
    ensure!(
        !a["File"].is_empty() && !a["Folder"].is_empty(),
        "Choose an executable and working folder."
    );
    Ok(a)
}
pub fn valid_id(id: &str) -> bool {
    (1..=64).contains(&id.len())
        && id
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
}
pub fn port(a: &App) -> Result<u16> {
    static RE: std::sync::LazyLock<Regex> = std::sync::LazyLock::new(|| {
        Regex::new(r#"(?:^|\s)--port(?:=|\s+)"?([0-9]{1,5})"?(?:\s|$)"#).unwrap()
    });
    if let Some(c) = RE.captures(&a["Arguments"]) {
        let n = c[1].parse().context("Invalid --port")?;
        ensure!(n != 0, "Invalid --port");
        Ok(n)
    } else {
        Ok(0)
    }
}
pub fn binding(a: &App) -> Result<String> {
    Ok(match port(a)? {
        0 => a["Id"].clone(),
        n => format!("port{n}"),
    })
}
/// Per-row only. Never let inherited environment settings lower integrity.
pub fn transfer_flags(value: &str) -> Result<u32> {
    let mut flags = 0;
    for item in value.split(',') {
        let bit = match item {
            "inspect" => 1,
            "zero" => 2,
            "delta" => 4,
            "gpu-check" => 8,
            "split" => 16,
            "overlap" => 32,
            "stream" => 64,
            "remote" => 128,
            "batch" => 256,
            "compact" => 512,
            _ => bail!("Unknown VRAMSHIFT_TRANSFER option."),
        };
        ensure!(flags & bit == 0, "Repeated transfer option.");
        flags |= bit;
    }
    ensure!(
        flags & 1 == 0 || flags & 14 == 0,
        "Use inspect separately from zero, delta or gpu-check."
    );
    ensure!(
        flags & 256 == 0 || (flags & 64 != 0 && flags & 14 != 0),
        "Use batch with stream and at least one of zero, delta or gpu-check."
    );
    ensure!(
        flags & 128 == 0 || flags == 128,
        "Use remote separately from other Windows transfer options."
    );
    Ok(flags)
}

pub fn env_vars(a: &App, expand: bool) -> Result<App> {
    let mut out = App::new();
    if a["Variables"].is_empty() {
        return Ok(out);
    }
    let key_pattern = Regex::new("^[A-Z_][A-Z_0-9]*$")?;
    let secret_pattern = Regex::new("KEY|TOKEN|SECRET|PASSWORD")?;
    let re = if cfg!(windows) {
        r"%([^%]+)%|\$\{([^}]+)\}|\$(\w+)"
    } else {
        r"\$\{([^}]+)\}|\$(\w+)"
    };
    let vars = Regex::new(re)?;
    for line in a["Variables"].lines().filter(|s| !s.trim().is_empty()) {
        let (k, v) = line.split_once('=').context("Expected NAME=value")?;
        let k = k.trim().to_ascii_uppercase();
        if k == "CUDA_VISIBLE_DEVICES" || k == "CUDA_DEVICE_ORDER" {
            ensure!(
                !v.is_empty() && !v.starts_with("@file:") && out.insert(k, v.to_owned()).is_none(),
                "Use one literal CUDA device setting."
            );
            continue;
        }
        if k == "VRAMSHIFT_BACKING_FILE" || k == "VRAMSHIFT_BACKING_FREE_MIB" {
            if k == "VRAMSHIFT_BACKING_FILE" {
                ensure!(
                    (cfg!(target_os = "linux")
                        && v.starts_with('/')
                        && !v.starts_with("//")
                        && !v.contains('\0'))
                        || v.len() > 3
                            && v.as_bytes()[0].is_ascii_alphabetic()
                            && v.as_bytes()[1..3] == *b":\\"
                            && !v[3..].contains([':', '\0']),
                    "Use one absolute path on a local drive."
                );
                #[cfg(windows)]
                if expand {
                    ensure!(Path::new(v).is_file(), "Missing backing file.");
                }
            } else {
                ensure!(
                    matches!(v.parse::<u32>(), Ok(1..=1048576)),
                    "Invalid backing threshold."
                );
            }
            ensure!(
                out.insert(k, v.to_string()).is_none(),
                "Duplicate backing option."
            );
            continue;
        }
        if cfg!(target_os = "linux")
            && k == "GGML_CUDA_ENABLE_UNIFIED_MEMORY"
            && a["Adapter"] == "llama"
            && a["Standalone"] == "false"
        {
            ensure!(
                v == "1" && out.insert(k, v.to_owned()).is_none(),
                "Use the managed setting for Linux Unified Memory."
            );
            continue;
        }
        ensure!(
            !matches!(
                k.as_str(),
                "VRAMSHIFT_RESUME_FILE" | "VRAMSHIFT_RESUME_SHA256"
            ),
            "Use the resume command for checkpoints."
        );
        if k == "VRAMSHIFT_ACCEPT_CHECKPOINT" {
            ensure!(
                v == "1" && out.insert(k, v.into()).is_none(),
                "Use VRAMSHIFT_ACCEPT_CHECKPOINT=1 once."
            );
            continue;
        }
        if k == planning::CPUS {
            planning::parse(v)?;
            ensure!(
                a["Standalone"] == "false" && out.insert(k, v.to_owned()).is_none(),
                "Use a single VRAMSHIFT_CPUS setting on a shared row."
            );
            continue;
        }
        if k == groups::LANE {
            groups::lane(v)?;
            ensure!(
                a["Standalone"] == "false" && out.insert(k, v.to_string()).is_none(),
                "Set VRAMSHIFT_LANE only once, on a shared app."
            );
            continue;
        }
        if k == "VRAMSHIFT_WORKING_SET_MIB" {
            ensure!(
                a["Standalone"] == "false"
                    && matches!(v.parse::<u32>(), Ok(256..=20480))
                    && (!cfg!(windows) || a["BudgetMiB"] == v)
                    && out.insert(k, v.to_owned()).is_none(),
                "Use one measured shared peak (256–20480 MiB). Match the explicit budget on Windows."
            );
            continue;
        }
        if k == "VRAMSHIFT_ALLOCATOR" {
            ensure!(
                cfg!(target_os = "linux")
                    && v == "managed"
                    && a["Standalone"] == "true"
                    && out.insert(k, v.to_owned()).is_none(),
                "Managed allocation requires a standalone Linux app."
            );
            continue;
        }
        if k == "VRAMSHIFT_CHECKPOINT" {
            ensure!(
                cfg!(target_os = "linux")
                    && a["Standalone"] == "false"
                    && (v == "stream" || (v == "managed" && a["Adapter"] == "llama"))
                    && out.insert(k, v.to_owned()).is_none(),
                "Use stream on a shared Linux server or managed on a shared Linux llama.cpp server."
            );
            continue;
        }
        if k == "VRAMSHIFT_HOST_MIB" {
            ensure!(
                v.bytes().all(|x| x.is_ascii_digit())
                    && matches!(v.parse::<u32>(), Ok(n @ 2..=16384) if n % 2 == 0)
                    && out.insert(k, v.to_string()).is_none(),
                "Use one even host extension from 2 to 16384 MiB."
            );
            continue;
        }
        if k == "VRAMSHIFT_TRANSFER" {
            transfer_flags(v)?;
            ensure!(
                out.insert(k, v.to_string()).is_none(),
                "Multiple transfer settings."
            );
            continue;
        }
        // The placement planner parses literal options before launch. Give it
        // the same pin limit as the worker, including legacy XML profiles.
        if matches!(k.as_str(), "NVSB_PINNED_MIB" | "VRAMSHIFT_PINNED_MIB") {
            ensure!(
                cfg!(windows) && a["Standalone"] == "false",
                "Pinned snapshots require a shared Windows row."
            );
            ensure!(
                v.eq_ignore_ascii_case("auto")
                    || (v.bytes().all(|b| b.is_ascii_digit())
                        && matches!(v.parse::<u32>(), Ok(0..=20480))),
                "Invalid pin limit"
            );
            ensure!(
                out.insert("NVSB_PINNED_MIB".into(), v.to_ascii_lowercase())
                    .is_none(),
                "Multiple pin limits."
            );
            continue;
        }
        ensure!(
            key_pattern.is_match(&k)
                && !["NVSB_", "CUDA_INJECTION", "LD_PRELOAD"]
                    .iter()
                    .any(|prefix| k.starts_with(prefix)),
            "Unsupported environment setting."
        );
        if !expand {
            ensure!(
                !secret_pattern.is_match(&k) || v.starts_with("@file:"),
                "Use @file: for credentials."
            );
            continue;
        }
        let v = vars.replace_all(v, |caps: &regex::Captures| {
            caps.iter()
                .skip(1)
                .flatten()
                .find_map(|c| env::var(c.as_str()).ok())
                .unwrap_or_else(|| caps[0].to_owned())
        });
        let val = if let Some(path) = v.strip_prefix("@file:") {
            ensure!(
                Path::new(path).is_absolute(),
                "Use an absolute @file: path."
            );
            let val = String::from_utf8(read_limited(path.as_ref())?)
                .context("Invalid variable file")?
                .trim()
                .to_owned();
            ensure!(!val.is_empty(), "Empty variable file");
            val
        } else {
            v.into_owned()
        };
        ensure!(!val.contains('\0'), "Invalid environment setting.");
        out.insert(k, val);
    }
    let disk = out.contains_key("VRAMSHIFT_BACKING_FILE");
    if let Some(spec) = out.get(groups::LANE) {
        let (_, parked) = groups::lane(spec)?;
        ensure!(
            !a.contains_key("Exclusive")
                && !out.contains_key("VRAMSHIFT_HOST_MIB")
                && !out.contains_key("VRAMSHIFT_CHECKPOINT")
                && out.get("VRAMSHIFT_WORKING_SET_MIB").is_some_and(|s|
                    s.parse::<u64>().is_ok_and(|peak| parked <= peak)),
            "Lanes need a measured peak covering parked memory, Exclusive off and normal GPU backing."
        );
    }
    let managed = out
        .get("VRAMSHIFT_CHECKPOINT")
        .is_some_and(|mode| mode == "managed");
    ensure!(
        !managed || !disk,
        "Managed memory and custom checkpoint storage cannot be combined."
    );
    if cfg!(target_os = "linux") && a["Adapter"] == "llama" && a["Standalone"] == "false" {
        ensure!(!out.contains_key("GGML_CUDA_ENABLE_UNIFIED_MEMORY") || managed,
            "Linux CUDA checkpoints cannot handle Unified Memory. Use VRAMSHIFT_CHECKPOINT=managed.");
    }
    ensure!(
        disk || !out.contains_key("VRAMSHIFT_BACKING_FREE_MIB"),
        "Missing backing file."
    );
    ensure!(
        !disk
            || !out
                .get("VRAMSHIFT_TRANSFER")
                .is_some_and(|v| v.split(',').any(|s| s == "inspect")),
        "Inspect exact RAM snapshots separately from disk backing."
    );
    ensure!(
        !disk || !out.get("VRAMSHIFT_TRANSFER").is_some_and(|v| v == "remote"),
        "Remote placement and file backing require separate runs."
    );
    ensure!(
        !out.contains_key("VRAMSHIFT_HOST_MIB")
            || out.get("VRAMSHIFT_TRANSFER").is_some_and(|v| v == "remote"),
        "The host extension requires the remote transfer mode."
    );
    Ok(out)
}
pub fn validate(a: &App, strict: bool) -> Result<()> {
    let exe = Path::new(&a["File"]);
    let dir = Path::new(&a["Folder"]);
    ensure!(
        exe.is_absolute() && exe.is_file() && dir.is_absolute() && dir.is_dir(),
        "Choose a local executable and working folder with absolute paths."
    );
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        ensure!(
            exe.metadata()?.permissions().mode() & 0o111 != 0,
            "Program is not executable."
        );
    }
    #[cfg(windows)]
    ensure!(
        a["File"].to_lowercase().ends_with(".exe"),
        "Select an .exe program."
    );
    let p = port(a)?;
    if a["Standalone"] == "false" {
        ensure!(
            cfg!(windows) || a["Adapter"] != "cuda",
            "Linux sharing requires a supported server."
        );
        if a["Adapter"] != "cuda" {
            ensure!(
                p > 0
                    && Regex::new(r"(?:^|\s)--port(?:=|\s)")?
                        .find_iter(&a["Arguments"])
                        .count()
                        == 1,
                "Use a single explicit --port."
            );
        }
        ensure!(
            !cfg!(windows) || a["Adapter"] != "basalt" || p == 8090,
            "The Windows Basalt bridge uses port 8090."
        );
    }
    if strict {
        ensure!(
            !Regex::new(r"(?i)--(?:api[-_]key|token|password)(?:=|\s)")?.is_match(&a["Arguments"]),
            "Keep secrets out of arguments."
        );
        let options = env_vars(a, false)?;
        if options.contains_key("VRAMSHIFT_TRANSFER")
            || (options.contains_key("VRAMSHIFT_BACKING_FILE")
                && !(cfg!(target_os = "linux")
                    && options
                        .get("VRAMSHIFT_CHECKPOINT")
                        .is_some_and(|s| s == "stream")
                    && options["VRAMSHIFT_BACKING_FILE"].starts_with('/')))
        {
            ensure!(
                cfg!(windows) && a["Standalone"] == "false",
                "Transfer experiments require a shared Windows row."
            );
        }
    }
    Ok(())
}

pub fn atomic(path: &Path, data: &[u8]) -> Result<()> {
    let mut f = tempfile::NamedTempFile::new_in(path.parent().context("Missing parent")?)?;
    f.write_all(data)?;
    f.as_file().sync_all()?;
    for _ in 0..10 {
        match f.persist(path) {
            Ok(_) => return Ok(()),
            Err(e) if e.error.kind() == std::io::ErrorKind::PermissionDenied => {
                f = e.file;
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
            Err(e) => return Err(e.error.into()),
        }
    }
    bail!("Cannot replace a locked file.")
}

pub fn checked(rows: Vec<App>) -> Result<Vec<App>> {
    ensure!(rows.len() <= 256, "Catalog must contain up to 256 apps.");
    let mut ids = std::collections::HashSet::new();
    let rows = rows
        .into_iter()
        .map(normalize)
        .collect::<Result<Vec<_>>>()?;
    for a in &rows {
        ensure!(ids.insert(&a["Id"]), "Duplicate app ID");
    }
    Ok(rows)
}
pub fn load(home: &Path, migrate: bool) -> Result<Vec<App>> {
    let path = home.join("apps.v1.json");
    if path.try_exists()? {
        #[derive(Deserialize)]
        struct Data {
            schema: u32,
            apps: Vec<App>,
        }
        let data: Data =
            serde_json::from_slice(&read_limited(&path)?).context("Invalid catalog")?;
        ensure!(data.schema == 1, "Unsupported catalog version.");
        return checked(data.apps);
    }
    let xml = home.join("apps.xml");
    if !xml.try_exists()? {
        return Ok(vec![]);
    }
    ensure!(migrate, "Run status once to migrate the XML catalog.");
    let bytes = read_limited(&xml)?;
    let s = std::str::from_utf8(&bytes)?.trim_start_matches('\u{feff}');
    let mut reader = quick_xml::Reader::from_str(s);
    let mut rows = vec![];
    let mut row = App::new();
    let mut depth = 0;
    let mut seen = false;
    use quick_xml::events::Event;
    reader.config_mut().expand_empty_elements = true;
    loop {
        match reader.read_event()? {
            Event::Start(e) => {
                let key = e.name().as_ref().to_owned();
                match depth {
                    0 => {
                        ensure!(key == "ArrayOfPreset" && !seen, "Invalid XML catalog");
                        seen = true;
                        depth = 1
                    }
                    1 => {
                        ensure!(key == "Preset", "Invalid XML row");
                        row.clear();
                        depth = 2
                    }
                    2 => {
                        let value = reader.read_text(e.name())?;
                        ensure!(
                            row.insert(key, quick_xml::escape::unescape(&value)?.into_owned())
                                .is_none(),
                            "Duplicate field"
                        );
                    }
                    _ => unreachable!(),
                }
            }
            Event::End(_) => {
                if depth == 2 {
                    rows.push(std::mem::take(&mut row));
                }
                depth -= 1
            }
            Event::Eof => break,
            Event::Decl(_) | Event::Comment(_) => (),
            Event::Text(e) if e.as_ref().trim().is_empty() => (),
            _ => bail!("Unexpected XML content"),
        }
    }
    ensure!(seen && depth == 0, "Incomplete XML catalog.");
    let rows = checked(rows)?;
    save(home, &rows)?;
    Ok(rows)
}
pub fn save(home: &Path, rows: &[App]) -> Result<()> {
    let bytes = serde_json::to_vec_pretty(&json!({"schema":1,"apps":checked(rows.to_vec())?}))?;
    ensure!(bytes.len() <= LIMIT, "Catalog exceeds 1 MiB.");
    atomic(&home.join("apps.v1.json"), &bytes)
}
pub fn get<'a>(rows: &'a [App], id: &str) -> Result<&'a App> {
    rows.iter()
        .find(|a| a["Id"] == id)
        .context("Unknown app ID. Refresh status.")
}

#[test]
fn pin_caps_are_consistent_in_preflight_and_launch() {
    let mut a = App::from([("Standalone".into(), "false".into())]);
    for expand in [false, true] {
        for key in ["NVSB_PINNED_MIB", "VRAMSHIFT_PINNED_MIB"] {
            for value in ["0", "128", "20480", "AUTO"] {
                a.insert("Variables".into(), format!("{key}={value}"));
                let result = env_vars(&a, expand);
                if cfg!(windows) {
                    assert_eq!(
                        result.unwrap()["NVSB_PINNED_MIB"],
                        value.to_ascii_lowercase()
                    );
                } else {
                    assert!(result.is_err());
                }
            }
        }
        for invalid in [
            "NVSB_PINNED_MIB=20481",
            "VRAMSHIFT_PINNED_MIB=-1",
            "NVSB_PINNED_MIB=@file:setting",
            "NVSB_READ=3",
            "NVSB_PINNED_MIB=0\nVRAMSHIFT_PINNED_MIB=auto",
        ] {
            a.insert("Variables".into(), invalid.into());
            assert!(env_vars(&a, expand).is_err());
        }
    }
}
