//! Per-user Linux install. Keep v1 directories and previous launcher names
//! readable for rollback. Only replace our own symlink and desktop entry.
use super::*;
use std::os::unix::fs::symlink;

fn inventory(base: &Path) -> Result<(String, V)> {
    let (manifest, digest) = kit::inventory(base)?;
    let f = &manifest["files"];
    let has = |name: &str| f[name].is_string();
    ensure!(
        (has("VRAMShift") ^ has("NVSwitchboard"))
            && (has("build/vramshift-policy") ^ has("build/nvsb"))
            && has("build/activity.so")
            && (has("experiment/launcher.py") || has("vramshiftctl")),
        "Incomplete Linux package."
    );
    Ok((digest[..16].into(), manifest))
}
fn link(path: &Path, to: &Path) -> Result<()> {
    let t = tempfile::tempdir_in(path.parent().unwrap())?;
    let new = t.path().join("link");
    symlink(to, &new)?;
    fs::rename(new, path)?;
    Ok(())
}
pub fn run(args: &[String]) -> Result<V> {
    let data = match env::var_os("XDG_DATA_HOME").filter(|p| !p.is_empty()) {
        Some(v) => PathBuf::from(v),
        None => PathBuf::from(env::var_os("HOME").context("Missing HOME")?).join(".local/share"),
    };
    ensure!(
        data.is_absolute()
            && !data
                .to_string_lossy()
                .contains(['"', '%', '$', '\n', '\r', '`', '\\']),
        "Choose a simple absolute data path."
    );
    let base = profile_dir(&data, "vramshift", "nvsb")?;
    let entry = data.join(if base.ends_with("nvsb") {
        "applications/io.github.syraxius.nvsb.desktop"
    } else {
        "applications/io.github.syraxius.vramshift.desktop"
    });
    let versions = base.join("versions");
    let current = base.join("current");
    let previous = base.join("previous");
    ensure!(args.len() <= 1, "Expected install, rollback or unlink.");
    let action = args.first().map(String::as_str).unwrap_or("install");
    if action == "unlink" {
        if entry.is_file() {
            let contents = fs::read_to_string(&entry)?;
            ensure!(
                ["VRAMShift", "NVSwitchboard"].iter().any(|n| contents
                    .lines()
                    .any(|l| l == format!("Exec=\"{}\"", current.join(n).display()))),
                "Unrelated shortcut."
            );
            fs::remove_file(entry)?;
        }
        return Ok(json!({"removed":"shortcut"}));
    }
    let target = match action {
        "rollback" => previous.canonicalize().context("No previous version.")?,
        "install" => {
            let root = root()?;
            let (version, m) = inventory(&root)?;
            fs::create_dir_all(&versions)?;
            let target = versions.join(&version);
            if !target.try_exists()? {
                let t = tempfile::tempdir_in(&versions)?;
                let staged = t.path().join(&version);
                for name in m["files"]
                    .as_object()
                    .unwrap()
                    .keys()
                    .map(String::as_str)
                    .chain(["manifest.json"])
                {
                    let dest = staged.join(name);
                    fs::create_dir_all(dest.parent().unwrap())?;
                    fs::copy(root.join(name), dest)?;
                }
                ensure!(
                    inventory(&staged)?.0 == version,
                    "Package changed while copying."
                );
                fs::rename(staged, &target)?;
            }
            target
        }
        _ => bail!("Expected install, rollback or unlink."),
    };
    ensure!(
        !target.is_symlink()
            && target
                .parent()
                .context("Missing version directory")?
                .canonicalize()?
                == versions.canonicalize()?,
        "Invalid version location."
    );
    let (version, m) = inventory(&target)?;
    ensure!(
        target.file_name() == Some(version.as_ref()),
        "Version mismatch."
    );
    let binary = if m["files"]["VRAMShift"].is_string() {
        "VRAMShift"
    } else {
        "NVSwitchboard"
    };
    let display_name = if binary == "VRAMShift" {
        "VRAMShift Unified Memory"
    } else {
        binary
    };
    let content=format!("[Desktop Entry]\nType=Application\nName={display_name}\nExec=\"{}\"\nTerminal=false\nCategories=Utility;\n",current.join(binary).display());
    fs::create_dir_all(entry.parent().unwrap())?;
    let old = current.canonicalize().ok();
    if let Some(ref old) = old {
        if old != &target {
            link(&previous, old)?
        }
    }
    link(&current, &target)?;
    if let Err(e) = catalog::atomic(&entry, content.as_bytes()) {
        if let Some(old) = old {
            link(&current, &old)?
        } else {
            fs::remove_file(current)?
        }
        return Err(e);
    }
    Ok(json!({"active":version}))
}
