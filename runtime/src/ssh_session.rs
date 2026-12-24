//! Optional Bash integration for the current user's SSH sessions.
//! Only an explicit CLI request edits the user's existing .bashrc.
use super::*;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};

// Remote commands reach .bashrc before most distributions' early return
// for noninteractive sessions. Login shells commonly source it from .profile.
const BLOCK: &str = r#"# >>> VRAMShift SSH >>>
if [ -n "${SSH_CONNECTION:-}" ] && [ -r "${XDG_CONFIG_HOME:-$HOME/.config}/vramshift-auto/session.sh" ]; then
    . "${XDG_CONFIG_HOME:-$HOME/.config}/vramshift-auto/session.sh"
fi
# <<< VRAMShift SSH <<<
"#;

fn change(path: &Path, enable: bool) -> Result<()> {
    let mut file = fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .context("Use an existing regular Bash startup file or source session.sh directly.")?;
    let meta = file.metadata()?;
    ensure!(
        meta.is_file()
            && meta.nlink() == 1
            && meta.uid() == unsafe { libc::geteuid() }
            && meta.mode() & 0o7022 == 0
            && meta.len() < LIMIT as u64,
        "Use a private regular .bashrc owned by your account."
    );
    let mut old = String::new();
    file.read_to_string(&mut old)?;
    let replaced = old.replacen(BLOCK, "", 1);
    ensure!(
        !replaced.contains(">>> VRAMShift SSH") && !replaced.contains("<<< VRAMShift SSH"),
        "The VRAMShift SSH block was edited. Preserve the changes and review it manually."
    );
    let next = if enable {
        format!("{BLOCK}{replaced}")
    } else {
        replaced
    };
    if old == next {
        return Ok(());
    }
    let mut staged = tempfile::NamedTempFile::new_in(path.parent().unwrap())?;
    staged.write_all(next.as_bytes())?;
    staged
        .as_file()
        .set_permissions(fs::Permissions::from_mode(meta.mode() & 0o777))?;
    let current = path.symlink_metadata()?;
    ensure!(
        current.dev() == meta.dev()
            && current.ino() == meta.ino()
            && fs::read(path)? == old.as_bytes(),
        "Bash startup file changed during setup."
    );
    staged.persist(path)?;
    Ok(())
}

pub fn configure(dir: &Path, lib: &str, enable: bool) -> Result<V> {
    let home = PathBuf::from(env::var_os("HOME").context("Missing HOME")?);
    ensure!(
        home.is_absolute()
            && unsafe { libc::geteuid() } != 0
            && dir == home.join(".config/vramshift-auto"),
        "SSH enrollment uses the current non-root user's default config directory."
    );
    if enable {
        ensure!(
            dir.join("session.sh").is_file()
                && fs::read(dir.join("enabled"))? == lib.as_bytes()
                && fs::read(dir.join("login"))? == lib.as_bytes(),
            "Enable automatic sharing for this installation first."
        );
    }
    change(&home.join(".bashrc"), enable)?;
    Ok(json!({"ssh":enable, "shell":"bash"}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reversible_ssh_only_before_noninteractive_return() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join(".bashrc");
        let script = tmp.path().join(".config/vramshift-auto/session.sh");
        fs::create_dir_all(script.parent().unwrap()).unwrap();
        fs::write(&script, "export MARK=joined\n").unwrap();
        fs::write(&path, "return\n# keep my settings\n").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
        change(&path, true).unwrap();
        change(&path, true).unwrap();
        for (ssh, expected) in [("", "none"), ("local-test", "joined")] {
            let output = Command::new("/bin/bash")
                .env_clear()
                .env("HOME", tmp.path())
                .env("SSH_CONNECTION", ssh)
                .args([
                    "--noprofile",
                    "--norc",
                    "-c",
                    r#". "$HOME/.bashrc"; printf %s "${MARK:-none}""#,
                ])
                .output()
                .unwrap();
            assert!(output.status.success());
            assert_eq!(output.stdout, expected.as_bytes());
        }
        let mut append = fs::OpenOptions::new().append(true).open(&path).unwrap();
        append.write_all(b"# later edit\n").unwrap();
        change(&path, false).unwrap();
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "return\n# keep my settings\n# later edit\n"
        );
        assert_eq!(path.metadata().unwrap().mode() & 0o777, 0o640);
        fs::write(&path, "# >>> VRAMShift SSH >>>\nmodified").unwrap();
        assert!(change(&path, false).is_err());
        let link = tmp.path().join("link");
        std::os::unix::fs::symlink(&path, &link).unwrap();
        assert!(change(&link, true).is_err());
    }
}
