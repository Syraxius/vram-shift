use anyhow::{bail, ensure, Context, Result};
use regex::Regex;
use serde_json::{json, Value as V};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::{Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, Instant},
};

mod automatic;
mod catalog;
mod cli;
mod concurrent;
mod diagnostics;
mod groups;
mod host;
mod inspection;
#[cfg(unix)]
mod install;
mod kit;
#[cfg(unix)]
mod linux;
mod planning;
mod policy;
#[cfg(any(windows, test))]
mod protocol;
mod recovery;
mod scheduler;
mod server;
mod session;
#[cfg(windows)]
mod spawn;
#[cfg(unix)]
mod ssh_session;
#[cfg(test)]
mod tests;
mod tuning;
mod watch;
#[cfg(windows)]
mod windows;

const LIMIT: usize = 1 << 20;
fn root() -> Result<PathBuf> {
    Ok(env::current_exe()?
        .parent()
        .context("Missing executable path")?
        .into())
}
// Keep older supervisors, shortcuts and catalogs in the same profile.
fn profile_dir(base: &Path, current: &str, legacy: &str) -> Result<PathBuf> {
    let old = base.join(legacy);
    Ok(if old.try_exists()? {
        old
    } else {
        base.join(current)
    })
}
fn data() -> Result<PathBuf> {
    #[cfg(windows)]
    let home = profile_dir(
        &PathBuf::from(env::var_os("LOCALAPPDATA").context("Missing LOCALAPPDATA")?),
        "VRAMShift",
        "NVSwitchboard",
    )?;
    #[cfg(unix)]
    let home = profile_dir(
        &match env::var_os("XDG_CONFIG_HOME").filter(|s| !s.is_empty()) {
            Some(p) => PathBuf::from(p),
            None => PathBuf::from(env::var_os("HOME").context("Missing HOME")?).join(".config"),
        },
        "vramshift",
        "nvsb",
    )?;
    ensure!(home.is_absolute(), "Expected absolute settings path.");
    fs::create_dir_all(&home)?;
    Ok(home)
}
fn sha(d: &[u8]) -> String {
    Sha256::digest(d)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}
fn uid() -> String {
    uuid::Uuid::new_v4().simple().to_string()
}
fn bounded(r: impl Read) -> Result<Vec<u8>> {
    let mut bytes = vec![];
    r.take((LIMIT + 1) as u64).read_to_end(&mut bytes)?;
    ensure!(bytes.len() <= LIMIT, "Input exceeds 1 MiB.");
    Ok(bytes)
}
fn read_limited(path: &Path) -> Result<Vec<u8>> {
    bounded(fs::File::open(path)?)
}
fn read_json(path: &Path) -> Result<V> {
    read_json_as(path)
}
fn read_json_as<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T> {
    let b = if path == Path::new("-") {
        bounded(std::io::stdin().lock())?
    } else {
        read_limited(path)?
    };
    serde_json::from_slice(b.strip_prefix(&[239, 187, 191]).unwrap_or(&b))
        .context("Invalid JSON input.")
}
fn private_file(path: &Path, v: &V) -> Result<()> {
    let mut f = fs::OpenOptions::new();
    f.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        f.mode(0o600);
    }
    f.open(path)?.write_all(&serde_json::to_vec_pretty(v)?)?;
    Ok(())
}
fn lock(name: &str) -> Result<fs::File> {
    let f = fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(data()?.join(name))?;
    f.lock()?;
    Ok(f)
}
fn silent(c: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x08000000);
    }
    c
}
fn main() {
    // A long-lived supervisor must not inherit the caller's capture pipes.
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Foundation::{SetHandleInformation, HANDLE_FLAG_INHERIT};
        for h in [
            std::io::stdin().as_raw_handle(),
            std::io::stdout().as_raw_handle(),
            std::io::stderr().as_raw_handle(),
        ] {
            unsafe {
                SetHandleInformation(h, HANDLE_FLAG_INHERIT, 0);
            }
        }
    }
    #[cfg(unix)]
    unsafe {
        libc::umask(0o077);
    }
    let inherited = automatic::separate();
    let args = env::args().skip(1).collect::<Vec<_>>();
    let result = match args.first().map(String::as_str) {
        Some("--device-order") => groups::cuda_order(),
        Some("--app-guardian") => {
            // The launch description is private to one anonymous pipe.
            use std::io::BufRead;
            let mut msg = String::new();
            let outcome = (|| -> Result<()> {
                std::io::stdin()
                    .lock()
                    .take(LIMIT as u64)
                    .read_line(&mut msg)?;
                ensure!(msg.ends_with('\n'), "Incomplete launch specification.");
                #[cfg(windows)]
                spawn::guard(&msg)?;
                #[cfg(unix)]
                linux::guard(&msg)?;
                Ok(())
            })();
            // Stdout after the handshake is exclusively the CUDA protocol.
            if outcome.is_err() {
                std::process::exit(1)
            }
            return;
        }
        Some("--scheduler") => {
            // The protocol has no terminal JSON envelope. If the guardian
            // closes its pipe, exit without another write to stdout.
            if scheduler::run().is_err() {
                std::process::exit(1)
            }
            return;
        }
        Some("--guardian") => session::serve().map(|_| V::Null),
        Some("auto") => automatic::run(&args[1..], inherited.as_deref()),
        Some("--desktop") => read_json(Path::new("-")).and_then(|v| {
            if v["op"] == "complete_setup" {
                return automatic::complete_setup(inherited.as_deref());
            }
            if v["op"] == "auto" {
                let words: Vec<String> = serde_json::from_value(v["args"].clone())?;
                ensure!(
                    matches!(words.first().map(String::as_str), Some("rule" | "disable"))
                        || words == ["enable"],
                    "Unsupported desktop operation."
                );
                if words[0] == "rule" {
                    diagnostics::require_pass()?;
                }
                automatic::run(&words, inherited.as_deref())
            } else {
                cli::dispatch(v, true)
            }
        }),
        Some("--worker") => kit::worker(&args[1..]),
        #[cfg(unix)]
        Some("install") => install::run(&args[1..]),
        Some("watch") => watch::run(&args[1..]),
        Some("tune") => tuning::run(&args[1..]),
        Some("check") => kit::check(&args[1..]),
        Some("--help" | "-h") | None => {
            println!("{}", cli::HELP);
            return;
        }
        _ => cli::parse(&args).and_then(|v| cli::dispatch(v, false)),
    };
    match result {
        Ok(result) => println!("{}", json!({"result":result})),
        Err(e) => {
            let error = if e.is::<std::io::Error>() {
                format!(
                    "Local I/O error ({:?})",
                    e.downcast_ref::<std::io::Error>().unwrap().kind()
                )
            } else {
                e.to_string().chars().take(256).collect()
            };
            println!("{}", json!({"error":error}));
            std::process::exit(1)
        }
    }
}
