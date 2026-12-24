//! Per-user CUDA startup. The launcher never scans, attaches to or
//! terminates another process. Native workers only act on their own CUDA state.
use super::*;
use std::collections::BTreeMap;

const TOOL: &str = "CUDA_INJECTION64_PATH";
const LIB: &str = if cfg!(windows) {
    "build/nvsb-apps.dll"
} else {
    "build/vramshift-auto.so"
};

fn folder() -> Result<PathBuf> {
    let home = data()?;
    Ok(home
        .parent()
        .context("Missing settings parent")?
        .join("vramshift-auto"))
}

fn local() -> Result<PathBuf> {
    let path = folder()?;
    if !path.try_exists()? {
        let builder = fs::DirBuilder::new();
        #[cfg(unix)]
        let builder = {
            use std::os::unix::fs::DirBuilderExt;
            let mut builder = builder;
            builder.mode(0o700);
            builder
        };
        if let Err(e) = builder.create(&path) {
            if e.kind() != std::io::ErrorKind::AlreadyExists {
                return Err(e.into());
            }
        }
    }
    ensure!(
        !path.is_symlink() && path.is_dir(),
        "Invalid automatic profile."
    );
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let meta = path.metadata()?;
        ensure!(
            meta.uid() == unsafe { libc::geteuid() } && meta.mode() & 0o077 == 0,
            "Automatic settings require a private user directory."
        );
    }
    Ok(path)
}

#[cfg(unix)]
const DRIVERS: [(&str, &str); 3] = [
    (
        "/lib/x86_64-linux-gnu/libcuda.so.1",
        "build/cuda/x86_64-linux-gnu/libcuda.so.1",
    ),
    ("/usr/lib64/libcuda.so.1", "build/cuda/lib64/libcuda.so.1"),
    ("/usr/lib/libcuda.so.1", "build/cuda/lib/libcuda.so.1"),
];

fn selected(_base: &Path) -> &'static str {
    #[cfg(unix)]
    for (driver, shim) in DRIVERS {
        if Path::new(driver).is_file() && _base.join(shim).is_file() {
            return shim;
        }
    }
    LIB
}

fn library() -> Result<String> {
    let base = root()?;
    let path = if cfg!(windows) {
        base.join("build").join(Path::new(LIB).file_name().unwrap())
    } else {
        base.join(selected(&base))
    };
    Ok(path
        .to_str()
        .context("CUDA library path must be UTF-8.")?
        .into())
}

// Clear only our loader for CLI children. Explicit launches supply their own
// pipes and target. Preserve a foreign tool so existing conflict checks apply.
pub fn separate() -> Option<String> {
    #[cfg(unix)]
    if let (Ok(base), Some(search)) = (root(), env::var_os("LD_LIBRARY_PATH")) {
        let paths: Vec<_> = env::split_paths(&search)
            .filter(|p| {
                !DRIVERS
                    .iter()
                    .any(|(_, shim)| base.join(shim).parent() == Some(p.as_path()))
            })
            .collect();
        if paths.is_empty() {
            env::remove_var("LD_LIBRARY_PATH");
        } else if let Ok(rest) = env::join_paths(paths) {
            env::set_var("LD_LIBRARY_PATH", rest);
        }
    }
    let path = env::var(TOOL).ok().filter(|s| !s.is_empty())?;
    if library().is_ok_and(|lib| lib == path) {
        env::remove_var(TOOL);
    }
    Some(path)
}

// Catalog supervision and diagnostics cannot share a card behind the
// automatic scheduler's back. The OS releases the same lease on process exit.
pub fn exclusive() -> Result<fs::File> {
    let f = fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(local()?.join("lease"))?;
    f.try_lock().context(
        "GPU in use. Close automatic CUDA apps before using a catalog session or GPU check.",
    )?;
    Ok(f)
}

fn read(path: &Path) -> Result<Option<String>> {
    if !path.try_exists()? {
        return Ok(None);
    }
    ensure!(
        !path.is_symlink() && path.is_file(),
        "Unexpected automatic profile file."
    );
    Ok(Some(String::from_utf8(read_limited(path)?)?))
}

#[cfg(unix)]
fn driver_dir(lib: &str) -> Option<&Path> {
    let path = Path::new(lib);
    DRIVERS
        .iter()
        .any(|(_, shim)| path.ends_with(shim))
        .then(|| path.parent())
        .flatten()
}

#[cfg(unix)]
mod login {
    use super::*;
    fn path(home: &Path) -> PathBuf {
        home.parent()
            .unwrap()
            .join("environment.d/90-vramshift.conf")
    }
    fn content(lib: &str) -> Result<String> {
        ensure!(
            !lib.contains(['\n', '\r', '\\', '"', '$', '%']),
            "Choose a simple installation path."
        );
        Ok(format!("# VRAMShift Unified Memory\n{TOOL}=\"{lib}\"\n"))
    }
    fn managed(file: &Path, text: &str, enable: bool) -> Result<()> {
        if let Some(existing) = read(file)? {
            if enable {
                ensure!(
                    existing == text,
                    "A different login setting already exists."
                );
            } else if existing == text {
                fs::remove_file(file)?;
            }
        } else if enable {
            let parent = file.parent().unwrap();
            fs::create_dir_all(parent)?;
            let mut tmp = tempfile::NamedTempFile::new_in(parent)?;
            tmp.write_all(text.as_bytes())?;
            tmp.persist_noclobber(file)?;
        }
        Ok(())
    }

    fn live(home: &Path, lib: &str, dir: &Path, enable: bool) -> Result<()> {
        let config = home.parent().unwrap();
        let dir = dir.to_str().context("Use a UTF-8 installation path.")?;
        ensure!(
            lib.starts_with('/')
                && !lib.chars().any(char::is_control)
                && !lib.contains(['\'', ':', ';', '$', '"', '\\', '}', '{']),
            "Choose a simple installation path."
        );
        // LightDM, Bash over SSH and service wrappers can all use the same
        // idempotent session file. Leave profilers and custom loaders intact.
        let session = format!(
            r#"# VRAMShift Unified Memory
if [ -r '{lib}' ] && [ -z "${{LD_PRELOAD:-}}" ] && [ "${{CUDA_INJECTION64_PATH:-{lib}}}" = '{lib}' ]; then
    export CUDA_INJECTION64_PATH='{lib}'
    case ":${{LD_LIBRARY_PATH:-}}:" in
        *':{dir}:'*) ;;
        *) export LD_LIBRARY_PATH='{dir}'"${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}" ;;
    esac
fi
"#
        );
        // systemd 255 reads user environment.d, but does not run environment
        // generators installed under ~/.config/systemd. Do not overwrite a
        // service manager's custom search path or introduce empty components.
        let environment = format!(
            "# VRAMShift Unified Memory\n{TOOL}=\"${{{TOOL}:-{lib}}}\"\nLD_LIBRARY_PATH=\"${{LD_LIBRARY_PATH:-{dir}}}\"\n"
        );
        let script = home.join("session.sh");
        let config_file = path(home);
        let xprofile = env::var_os("HOME")
            .map(PathBuf::from)
            .filter(|h| h.join(".config") == config)
            .filter(|_| !enable || Path::new("/usr/sbin/lightdm-session").is_file())
            .map(|h| h.join(".xprofile"));
        // LightDM on Mint reads .xprofile directly. Never append to, replace
        // or follow a user profile. Existing profiles can source session.sh.
        let mut files = vec![(&script, &session), (&config_file, &environment)];
        if let Some(ref file) = xprofile {
            if !file.is_symlink() && (!enable || !file.try_exists()?) {
                files.push((file, &session));
            }
        }
        if !enable {
            for (file, text) in files {
                if !file.is_symlink()
                    && file
                        .metadata()
                        .is_ok_and(|m| m.is_file() && m.len() == text.len() as u64)
                {
                    managed(file, text, false)?;
                }
            }
            return Ok(());
        }
        let mut created = vec![];
        for (file, text) in files {
            let existing = file.symlink_metadata().is_ok();
            if let Err(error) = managed(file, text, true) {
                for (path, contents) in created {
                    let _ = managed(path, contents, false);
                }
                return Err(error);
            }
            if !existing {
                created.push((file.as_path(), text.as_str()));
            }
        }
        Ok(())
    }

    pub fn change(home: &Path, lib: &str, enable: bool) -> Result<()> {
        if let Some(dir) = driver_dir(lib) {
            return live(home, lib, dir, enable);
        }
        managed(&path(home), &content(lib)?, enable)
    }
}

#[cfg(windows)]
mod login {
    use super::*;
    use windows_sys::Win32::{Foundation::*, System::Registry::*, UI::WindowsAndMessaging::*};
    const ENV: *const u16 = windows_sys::w!("Environment");
    const KEY: *const u16 = windows_sys::w!("CUDA_INJECTION64_PATH");

    fn existing() -> Result<Option<String>> {
        let mut value = vec![0u16; 32768];
        let mut size = (value.len() * 2) as u32;
        let status = unsafe {
            RegGetValueW(
                HKEY_CURRENT_USER,
                ENV,
                KEY,
                RRF_RT_REG_SZ | RRF_NOEXPAND,
                std::ptr::null_mut(),
                value.as_mut_ptr().cast(),
                &mut size,
            )
        };
        if status == ERROR_FILE_NOT_FOUND {
            return Ok(None);
        }
        ensure!(
            status == ERROR_SUCCESS && size >= 2 && size % 2 == 0,
            "Cannot read the existing CUDA login setting."
        );
        Ok(Some(String::from_utf16(&value[..size as usize / 2 - 1])?))
    }
    pub fn change(_: &Path, lib: &str, enable: bool) -> Result<()> {
        if let Some(current) = existing()? {
            if enable {
                ensure!(
                    current == lib,
                    "A CUDA profiler or another installation already owns the user login setting."
                );
                return Ok(());
            }
            if current != lib {
                return Ok(());
            }
        } else if !enable {
            return Ok(());
        }
        let value: Vec<_> = lib.encode_utf16().chain([0]).collect();
        let result = unsafe {
            if enable {
                RegSetKeyValueW(
                    HKEY_CURRENT_USER,
                    ENV,
                    KEY,
                    REG_SZ,
                    value.as_ptr().cast(),
                    (value.len() * 2) as u32,
                )
            } else {
                RegDeleteKeyValueW(HKEY_CURRENT_USER, ENV, KEY)
            }
        };
        ensure!(
            result == ERROR_SUCCESS,
            "Cannot update the current user's CUDA login setting."
        );
        // Explorer picks this up for newly opened programs. Existing terminals
        // and editors retain their copy of the old environment.
        unsafe {
            SendMessageTimeoutW(
                HWND_BROADCAST,
                WM_SETTINGCHANGE,
                0,
                ENV as isize,
                SMTO_ABORTIFHUNG,
                500,
                std::ptr::null_mut(),
            );
        }
        Ok(())
    }
}

fn valid_program(name: &str) -> bool {
    !name.is_empty()
        && name.len() < 1024
        && name.trim() == name
        && !matches!(name, "." | "..")
        && !name.contains(['/', '\\', '*', '?'])
        && !name.chars().any(char::is_control)
}
fn valid_rule(value: &str) -> bool {
    matches!(value, "exclude" | "low" | "normal" | "high")
}

fn rules(dir: &Path) -> Result<BTreeMap<String, String>> {
    let mut items = BTreeMap::new();
    for line in read(&dir.join("rules"))?.unwrap_or_default().lines() {
        let (value, name) = line.split_once('\t').context("Malformed app rule.")?;
        ensure!(
            valid_program(name) && valid_rule(value),
            "Malformed app rule."
        );
        items.insert(name.into(), value.into());
    }
    Ok(items)
}

fn update_rule(dir: &Path, name: &str, value: &str) -> Result<()> {
    ensure!(
        valid_program(name),
        "Use an executable name without folders or wildcards."
    );
    ensure!(valid_rule(value) || value == "default", "Unknown rule.");
    let mut items = rules(dir)?;
    items.retain(|key, _| {
        if cfg!(windows) {
            !key.eq_ignore_ascii_case(name)
        } else {
            key != name
        }
    });
    if value != "default" {
        items.insert(name.into(), value.into());
    }
    let text: String = items
        .into_iter()
        .map(|(name, kind)| format!("{kind}\t{name}\n"))
        .collect();
    ensure!(text.len() < 16384, "Too many application rules.");
    catalog::atomic(&dir.join("rules"), text.as_bytes())
}

fn verified_library() -> Result<String> {
    let (manifest, _) = kit::inventory(&root()?)?;
    let ctl = format!("vramshiftctl{}", env::consts::EXE_SUFFIX);
    ensure!(
        manifest["files"][selected(&root()?)].is_string() && manifest["files"][ctl].is_string(),
        "Install the complete automatic kit first."
    );
    let lib = library()?;
    #[cfg(unix)]
    if let Some(dir) = driver_dir(&lib) {
        ensure!(
            !dir.is_symlink()
                && fs::read_dir(dir)?.count() == 1
                && !lib.contains([':', ';', '\n', '\r', '$']),
            "Use a dedicated CUDA driver directory in a simple installation path."
        );
    }
    Ok(lib)
}

// Never trust a UI flag for the GPU test. Serialize against rechecks and
// explicit changes so a concurrent Off always wins, even on the first run.
pub fn complete_setup(inherited: Option<&str>) -> Result<V> {
    let _check = lock("requests.lock")?;
    diagnostics::require_pass()?;
    let _guard = lock("automatic.lock")?;
    let dir = local()?;
    if !has_preference(&dir)? {
        change(&dir, &verified_library()?, "enable", inherited)?;
    }
    status()
}

// A recheck closes admission until it passes. Keep the user's login choice
// intact so a failed or interrupted test can be retried. Never touch a
// scoped trial, an unrelated version or a user who switched sharing off.
pub fn recheck(passed: bool) -> Result<()> {
    let _guard = lock("automatic.lock")?;
    let dir = folder()?;
    let lib = library()?;
    if read(&dir.join("login"))?.as_deref() == Some(&lib) && read(&dir.join("disabled"))?.is_none()
    {
        let enabled = dir.join("enabled");
        match (passed, read(&enabled)?) {
            (false, Some(path)) if path == lib => fs::remove_file(enabled)?,
            (true, None) => catalog::atomic(&enabled, lib.as_bytes())?,
            _ => (),
        }
    }
    Ok(())
}

pub(super) fn has_preference(dir: &Path) -> Result<bool> {
    // A scoped trial or another active kit is also an existing choice.
    for name in ["disabled", "enabled", "login"] {
        if read(&dir.join(name))?.is_some() {
            return Ok(true);
        }
    }
    Ok(false)
}

// The marker is the live switch. No pre-existing environment slot is
// overwritten and turning off cannot unregister a replacement profiler.
fn change(dir: &Path, lib: &str, action: &str, inherited: Option<&str>) -> Result<()> {
    let enabled = dir.join("enabled");
    let login = dir.join("login");
    let old = read(&enabled)?;
    let previous = read(&login)?;
    let disabled = dir.join("disabled");
    if action == "disable" {
        // Remember Off even when a profiler prevented initial enrollment.
        catalog::atomic(&disabled, b"1")?;
        if old.is_some() {
            fs::remove_file(enabled)?;
        }
        if let Some(path) = previous {
            login::change(dir, &path, false)?;
            fs::remove_file(login)?;
        }
        return Ok(());
    }
    ensure!(
        inherited.is_none_or(|path| path == lib),
        "Another CUDA tool is active. Leave its settings intact and use a clean session."
    );
    ensure!(
        old.as_deref().is_none_or(|p| p == lib) && previous.as_deref().is_none_or(|p| p == lib),
        "Turn off the previous automatic installation before switching versions."
    );
    ensure!(
        lib.len() < 4096 && (!cfg!(windows) || lib.encode_utf16().count() < 1024),
        "Choose a shorter installation path."
    );
    if !dir.join("rules").try_exists()? {
        catalog::atomic(&dir.join("rules"), b"")?;
    }
    rules(dir)?;
    if action == "enable" {
        // Record intent before changing login. A later disable can undo a
        // partial write, even if installation moved between invocations.
        if previous.is_none() {
            catalog::atomic(&login, lib.as_bytes())?;
        }
        if let Err(error) = login::change(dir, lib, true) {
            if previous.is_none() {
                let _ = fs::remove_file(login);
            }
            return Err(error);
        }
    } else {
        ensure!(
            action == "session" && previous.is_none(),
            "Login activation is already configured."
        );
    }
    catalog::atomic(&enabled, lib.as_bytes())?;
    if action == "enable" && read(&disabled)?.is_some() {
        fs::remove_file(disabled)?;
    }
    Ok(())
}

fn live(path: &Path) -> Option<V> {
    let pid: u32 = path
        .file_name()?
        .to_str()?
        .strip_prefix("app-")?
        .parse()
        .ok()?;
    if path.is_symlink() || !path.is_file() {
        return None;
    }
    let f = fs::File::open(path).ok()?;
    #[cfg(unix)]
    match f.try_lock() {
        // Process exit releases the row even if its numeric PID is reused.
        Ok(()) => {
            if host::started(pid).is_none() {
                let _ = fs::remove_file(path);
            }
            return None;
        }
        Err(fs::TryLockError::WouldBlock) => (),
        _ => return None,
    }
    host::started(pid)?;
    let line = String::from_utf8(bounded(f).ok()?).ok()?;
    let mut fields = line.lines().next()?.split('\t');
    let state = fields.next()?;
    let priority = fields.next()?;
    let turns: u32 = fields.next()?.parse().ok()?;
    let tracked: u64 = fields.next()?.parse().ok()?;
    let name = fields.next()?;
    if !valid_program(name)
        || !matches!(priority, "high" | "normal" | "low")
        || !matches!(
            state,
            "ready"
                | "waiting"
                | "active"
                | "bypassed"
                | "saving"
                | "parked"
                | "restoring"
                | "retrying"
                | "resident"
        )
    {
        return None;
    }
    Some(
        json!({"pid":pid,"name":name,"state":state,"priority":priority,"turns":turns,
        "tracked_mib":cfg!(windows).then_some(tracked)}),
    )
}

pub fn status() -> Result<V> {
    let dir = folder()?;
    let mut apps = vec![];
    if dir.try_exists()? {
        local()?;
        for item in fs::read_dir(&dir)?.flatten() {
            if let Some(app) = live(&item.path()) {
                apps.push(app);
            }
        }
        apps.sort_by_key(|a| a["pid"].as_u64());
    }
    let registered = read(&dir.join("enabled"))?;
    let lib = library()?;
    Ok(
        json!({"enabled":registered.is_some(),"login":dir.join("login").is_file(),
        "this_install":registered.as_deref()==Some(&lib),"needs_setup":!has_preference(&dir)?,
        "live_swapping":cfg!(windows) || selected(&root()?) != LIB,
        "apps":apps,"rules":rules(&dir)?}),
    )
}

// Share the desktop's first-use path with unattended installs. Neither the
// preflight nor the returned status can authorize activation. complete_setup
// checks the matching receipt and re-reads user intent under both locks.
fn preflight(current: &V) -> Result<()> {
    ensure!(
        current["enabled"] == false || current["this_install"] == true,
        "Another kit is active. Finish its jobs and turn off that kit before switching."
    );
    ensure!(
        current["apps"].as_array().is_some_and(Vec::is_empty),
        "Let the active CUDA apps finish before setup."
    );
    Ok(())
}

fn setup(inherited: Option<&str>) -> Result<V> {
    preflight(&status()?)?;
    let receipt = diagnostics::run(true)?;
    let automatic = complete_setup(inherited)?;
    Ok(json!({"gpu_check":receipt,"automatic":automatic}))
}

pub fn run(args: &[String], inherited: Option<&str>) -> Result<V> {
    let words = args.iter().map(String::as_str).collect::<Vec<_>>();
    if words == ["status"] {
        return status();
    }
    if words == ["setup"] {
        return setup(inherited);
    }
    let _check = if words == ["enable"] {
        let guard = lock("requests.lock")?;
        diagnostics::require_pass()?;
        Some(guard)
    } else {
        None
    };
    let _guard = lock("automatic.lock")?;
    let dir = local()?;
    let lib = library()?;
    match words.as_slice() {
        ["enable"] | ["enable","--session"] => {
            let verified = verified_library()?;
            change(&dir,&verified,if words.len()==1 {"enable"} else {"session"},inherited)?;
        }
        #[cfg(unix)]
        ["ssh",mode @ ("enable"|"disable")] => return ssh_session::configure(&dir,&lib,*mode=="enable"),
        ["disable"] => change(&dir,&lib,"disable",inherited)?,
        ["rule",name,value]=>update_rule(&dir,name,value)?,
        _=>bail!("Expected auto status, setup, enable [--session], disable or rule PROGRAM exclude|low|normal|high|default.")
    }
    let mut result = status()?;
    if words == ["enable", "--session"] {
        result["library"] = json!(lib);
        #[cfg(unix)]
        if let Some(dir) = driver_dir(&lib) {
            result["driver_dir"] = json!(dir);
        }
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn setup_leaves_live_processes_and_other_installations_alone() {
        for (enabled, ours, apps, ok) in [
            (false, false, json!([]), true),
            (true, true, json!([]), true),
            (true, false, json!([]), false),
            (true, true, json!([{"pid": 42}]), false),
            (false, false, json!([{"pid": 42}]), false),
            (true, true, V::Null, false),
        ] {
            assert_eq!(
                preflight(&json!({"enabled":enabled,"this_install":ours,"apps":apps})).is_ok(),
                ok
            );
        }
    }

    #[test]
    fn rules_never_accept_paths_or_forged_lines() {
        let dir = tempfile::tempdir().unwrap();
        let d = dir.path();
        for s in [
            "",
            ".",
            "..",
            "*.exe",
            "a\tb",
            "a\nexclude\tb",
            "/home/app",
            "C:\\foo.exe",
            " x",
        ] {
            assert!(update_rule(d, s, "exclude").is_err());
        }
        assert!(update_rule(d, "app", "rogue").is_err());
        update_rule(d, "python3.12", "exclude").unwrap();
        update_rule(d, "cuda app", "high").unwrap();
        update_rule(d, "cuda app", "low").unwrap();
        assert_eq!(rules(d).unwrap()["cuda app"], "low");
        update_rule(d, "python3.12", "default").unwrap();
        assert_eq!(rules(d).unwrap().len(), 1);
    }

    #[test]
    fn desktop_defaults_respect_opt_out_and_session_boundaries() {
        let dir = tempfile::tempdir().unwrap();
        let d = dir.path();
        assert!(!has_preference(d).unwrap());
        update_rule(d, "app", "exclude").unwrap();
        assert!(!has_preference(d).unwrap());
        change(d, "ours", "session", None).unwrap();
        assert!(has_preference(d).unwrap());
        assert!(!d.join("login").exists());
        change(d, "ours", "disable", None).unwrap();
        assert!(has_preference(d).unwrap());
        assert!(!d.join("enabled").exists());
        change(d, "other", "session", None).unwrap();
        assert!(d.join("disabled").exists());
        assert_eq!(rules(d).unwrap()["app"], "exclude");
    }

    #[test]
    fn private_switch_preserves_rules_and_conflicting_tools() {
        let dir = tempfile::tempdir().unwrap();
        let d = dir.path();
        assert!(change(d, "our", "session", Some("profiler")).is_err());
        assert!(!d.join("enabled").exists());
        update_rule(d, "app", "exclude").unwrap();
        change(d, "our", "session", None).unwrap();
        assert!(change(d, "another", "session", None).is_err());
        assert_eq!(read(&d.join("enabled")).unwrap().as_deref(), Some("our"));
        for _ in 0..2 {
            change(d, "our", "disable", None).unwrap();
        }
        assert!(!d.join("enabled").exists());
        assert_eq!(rules(d).unwrap()["app"], "exclude");
    }

    #[cfg(unix)]
    #[test]
    fn live_session_preserves_paths_and_foreign_tools() {
        let tmp = tempfile::tempdir().unwrap();
        let home = tmp.path().join("vramshift-auto");
        let lib = tmp.path().join("kit with space").join(DRIVERS[0].1);
        fs::create_dir_all(lib.parent().unwrap()).unwrap();
        fs::write(&lib, b"").unwrap();
        let lib = lib.to_str().unwrap();
        let search = driver_dir(lib).unwrap().to_str().unwrap();
        login::change(&home, lib, true).unwrap();
        let gen = tmp.path().join("environment.d/90-vramshift.conf");
        let session = home.join("session.sh");
        let settings = fs::read_to_string(&gen).unwrap();
        assert!(settings.contains(&format!("${{{TOOL}:-{lib}}}")));
        assert!(settings.contains(&format!("${{LD_LIBRARY_PATH:-{search}}}")));
        for (tool, before, after) in [
            ("", "", search.to_owned()),
            ("", "/foo:/bar", format!("{search}:/foo:/bar")),
            (lib, "/foo", format!("{search}:/foo")),
            ("other", "/foo", "/foo".to_owned()),
        ] {
            let shell = Command::new("/bin/sh")
                .env_clear()
                .env(TOOL, tool)
                .env("LD_LIBRARY_PATH", before)
                .args([
                    "-ec",
                    r#". "$1" && . "$1" && printf '%s' "$LD_LIBRARY_PATH""#,
                    "test",
                ])
                .arg(&session)
                .output()
                .unwrap();
            assert!(shell.status.success());
            assert_eq!(String::from_utf8(shell.stdout).unwrap(), after);
        }
        fs::write(&session, b"keep").unwrap();
        login::change(&home, lib, false).unwrap();
        assert_eq!(fs::read(session).unwrap(), b"keep");
        assert!(!gen.exists());
        assert!(login::change(&home, lib, true).is_err());
        assert!(!gen.exists());
    }

    #[cfg(unix)]
    #[test]
    fn login_round_trip_does_not_clobber_foreign_files() {
        let dir = tempfile::tempdir().unwrap();
        let d = dir.path().join("vramshift-auto");
        fs::create_dir(&d).unwrap();
        let path = dir.path().join("environment.d/90-vramshift.conf");
        assert!(change(&d, "/bad/$lib", "enable", None).is_err());
        change(&d, "/kit with spaces/tool.so", "enable", None).unwrap();
        assert!(fs::read_to_string(&path)
            .unwrap()
            .contains("CUDA_INJECTION64_PATH=\"/kit with spaces/tool.so\""));
        change(&d, "/kit with spaces/tool.so", "disable", None).unwrap();
        assert!(!path.exists());
        assert!(d.join("disabled").is_file());
        assert!(change(&d, "/kit/tool.so", "enable", Some("profiler")).is_err());
        assert!(d.join("disabled").is_file());
        change(&d, "/kit/tool.so", "enable", None).unwrap();
        assert!(!d.join("disabled").exists());
        fs::write(&path, b"external").unwrap();
        change(&d, "/kit/tool.so", "disable", None).unwrap();
        assert!(change(&d, "/kit/tool.so", "enable", None).is_err());
        assert_eq!(fs::read(&path).unwrap(), b"external");
    }
}
