//! Launch a child with only its two CUDA control pipe ends and stdio.
//! Windows' default handle inheritance would leak sibling pipe ends.
use super::*;
use catalog::App;
use std::{
    io::{BufRead, BufReader},
    os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle},
    ptr::{null, null_mut},
    sync::mpsc::{self, Receiver},
};
use windows_sys::Win32::{Foundation::*, System::Threading::*};

pub struct Process {
    pub pid: u32,
    handle: OwnedHandle,
    pub events: Receiver<String>,
    pub send: Box<dyn Write + Send>,
    pub guard: Option<session::Owned>,
}
fn ok(value: i32) -> Result<()> {
    if value == 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    Ok(())
}
impl Process {
    pub fn alive(&self) -> bool {
        unsafe { WaitForSingleObject(self.handle.as_raw_handle(), 0) == WAIT_TIMEOUT }
    }
    pub fn close(&self) -> Result<()> {
        let handle = self.handle.as_raw_handle();
        unsafe {
            if self.alive() && TerminateProcess(handle, 1) == 0 {
                // A child exiting after a CUDA error may already be terminating.
                // Wait for its handle before reporting a second failure.
                ensure!(
                    WaitForSingleObject(handle, 10000) == WAIT_OBJECT_0,
                    "Could not stop child."
                );
                return Ok(());
            }
            ensure!(
                WaitForSingleObject(handle, 10000) == WAIT_OBJECT_0,
                "App did not exit."
            );
        }
        Ok(())
    }
    pub fn sample(&self) -> Result<(u64, u64)> {
        sample(self.handle.as_raw_handle())
    }
}
impl Drop for Process {
    fn drop(&mut self) {
        let _ = self.close();
    }
}
pub fn current_sample() -> Result<(u64, u64)> {
    sample(unsafe { GetCurrentProcess() })
}
fn sample(handle: HANDLE) -> Result<(u64, u64)> {
    use windows_sys::Win32::System::ProcessStatus::*;
    let mut info = PROCESS_MEMORY_COUNTERS::default();
    let mut count = 0;
    unsafe {
        ok(GetProcessMemoryInfo(
            handle,
            &mut info,
            size_of_val(&info) as u32,
        ))?;
        ok(GetProcessHandleCount(handle, &mut count))?;
    }
    Ok((count.into(), info.WorkingSetSize as u64))
}
fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}
fn environment(
    a: &App,
    read: HANDLE,
    write: HANDLE,
    plan: &groups::Placement,
    limits: &[u64],
    pins: u64,
) -> Result<Vec<u16>> {
    let mut vars = App::new();
    for (key, v) in env::vars() {
        let key = key.to_uppercase();
        ensure!(
            key != "CUDA_INJECTION64_PATH" || v.is_empty(),
            "A CUDA tool is already configured."
        );
        if !key.starts_with("NVSB_") && !matches!(key.as_str(), "PYTHONPATH" | "PYTHONNOUSERSITE") {
            vars.insert(key, v);
        }
    }
    let mut target = PathBuf::from(&a["File"]);
    let forward = a["Adapter"] == "basalt";
    if forward {
        let base = Path::new(&a["Folder"]);
        let tf = base
            .ancestors()
            .nth(2)
            .context("Missing Basalt installation")?;
        target = base.join("bin/basalt.exe");
        let pkgs = if tf.join("runtime/python312/.ready").is_file() {
            tf.join("runtime/python312/packages")
        } else {
            base.join(".venv/Lib/site-packages")
        };
        vars.insert("PYTHONPATH".into(), pkgs.display().to_string());
        vars.insert("PYTHONNOUSERSITE".into(), "1".into());
        vars.insert("PYTHONUTF8".into(), "1".into());
        vars.insert(
            "PATH".into(),
            format!(
                "{};{}",
                tf.join("runtime/cuda13").display(),
                env::var("PATH")?
            ),
        );
    }
    vars.remove("VRAMSHIFT_TRANSFER");
    vars.remove("VRAMSHIFT_HOST_MIB");
    vars.remove("VRAMSHIFT_BACKING_FILE");
    vars.remove("VRAMSHIFT_BACKING_FREE_MIB");
    vars.remove("VRAMSHIFT_RESUME_FILE");
    vars.remove("VRAMSHIFT_RESUME_SHA256");
    vars.extend(catalog::env_vars(a, true)?);
    vars.remove(planning::CPUS);
    vars.remove(groups::LANE);
    vars.extend(recovery::app_environment(a));
    let cap: u64 = limits.iter().sum();
    if plan.multi_host {
        vars.insert("CUDA_VISIBLE_DEVICES".into(), plan.ids.join(","));
    }
    vars.insert("NVSB_GPU_IDS".into(), plan.ids.join(","));
    vars.insert(
        "NVSB_GPU_CAPS".into(),
        limits
            .iter()
            .map(u64::to_string)
            .collect::<Vec<_>>()
            .join(","),
    );
    for suffix in ["BACKING_FILE", "BACKING_FREE_MIB", "HOST_MIB"] {
        if let Some(value) = vars.remove(&format!("VRAMSHIFT_{suffix}")) {
            vars.insert(format!("NVSB_{suffix}"), value);
        }
    }
    if let Some(value) = vars.remove("VRAMSHIFT_TRANSFER") {
        vars.insert(
            "NVSB_TILES".into(),
            catalog::transfer_flags(&value)?.to_string(),
        );
    }
    let dll = root()?.join("build/nvsb-apps.dll");
    ensure!(
        target.is_file() && dll.is_file(),
        "Missing executable or CUDA component."
    );
    for (key, v) in [
        ("NVSB_READ", (read as usize).to_string()),
        ("NVSB_WRITE", (write as usize).to_string()),
        ("NVSB_APP_TARGET", target.display().to_string()),
        ("NVSB_CAP_MIB", cap.to_string()),
        ("NVSB_PINNED_MIB", pins.to_string()),
        ("NVSB_RECOVERY", "1".to_string()),
        ("NVSB_REPORT_V2", "1".to_string()),
        ("NVSB_ADAPTIVE", "1".to_string()),
        ("NVSB_LAB_SAVE", "1".to_string()),
        (
            if forward {
                "NVSB_TOOL"
            } else {
                "CUDA_INJECTION64_PATH"
            },
            dll.display().to_string(),
        ),
    ] {
        vars.insert(key.into(), v);
    }
    Ok(vars
        .into_iter()
        .flat_map(|(k, v)| wide(&format!("{k}={v}")))
        .chain([0])
        .collect())
}
struct Attributes(LPPROC_THREAD_ATTRIBUTE_LIST);
impl Drop for Attributes {
    fn drop(&mut self) {
        unsafe { DeleteProcThreadAttributeList(self.0) }
    }
}
fn launch_native(a: &App, plan: &groups::Placement, limits: &[u64], pins: u64) -> Result<Process> {
    let cpus = planning::affinity(a)?;
    let (input, send) = std::io::pipe()?;
    let (reader, output) = std::io::pipe()?;
    let log = session::log(data()?.join(format!("{}.log", a["Id"])))?;
    let stdin = fs::File::open("NUL")?;
    let handles = [
        input.as_raw_handle(),
        output.as_raw_handle(),
        log.as_raw_handle(),
        stdin.as_raw_handle(),
    ];
    let env = environment(a, handles[0], handles[1], plan, limits, pins)?;
    let file = wide(&a["File"]);
    let cwd = wide(&a["Folder"]);
    let mut line = wide(&format!("\"{}\" {}", a["File"], a["Arguments"]));
    let mut pi = PROCESS_INFORMATION::default();
    // All four temporary handles and the backing attribute memory remain
    // alive until CreateProcessW returns. Their owners close them on all paths.
    let handle = unsafe {
        for h in handles {
            ok(SetHandleInformation(
                h,
                HANDLE_FLAG_INHERIT,
                HANDLE_FLAG_INHERIT,
            ))?;
        }
        let mut bytes = 0;
        InitializeProcThreadAttributeList(null_mut(), 1, 0, &mut bytes);
        ensure!(bytes > 0, "No handle list.");
        let mut buf = vec![0usize; bytes.div_ceil(size_of::<usize>())];
        let list = buf.as_mut_ptr().cast();
        ok(InitializeProcThreadAttributeList(list, 1, 0, &mut bytes))?;
        let _attrs = Attributes(list);
        ok(UpdateProcThreadAttribute(
            list,
            0,
            PROC_THREAD_ATTRIBUTE_HANDLE_LIST as usize,
            handles.as_ptr().cast(),
            size_of_val(&handles),
            null_mut(),
            null(),
        ))?;
        let mut si = STARTUPINFOEXW {
            lpAttributeList: list,
            ..Default::default()
        };
        si.StartupInfo.cb = size_of_val(&si) as u32;
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        si.StartupInfo.hStdInput = handles[3];
        si.StartupInfo.hStdOutput = handles[2];
        si.StartupInfo.hStdError = handles[2];
        ok(CreateProcessW(
            file.as_ptr(),
            line.as_mut_ptr(),
            null(),
            null(),
            1,
            EXTENDED_STARTUPINFO_PRESENT
                | CREATE_UNICODE_ENVIRONMENT
                | CREATE_NO_WINDOW
                | if cpus.is_some() { CREATE_SUSPENDED } else { 0 },
            env.as_ptr().cast(),
            cwd.as_ptr(),
            &si.StartupInfo,
            &mut pi,
        ))?;
        let thread = OwnedHandle::from_raw_handle(pi.hThread);
        let process = OwnedHandle::from_raw_handle(pi.hProcess);
        if let Some(mask) = cpus {
            // Apply only to this worker. Its first instruction runs after selection.
            // A Windows job object can override a narrower request even
            // when the affinity setter reports success. Verify before resume.
            let mut actual = 0;
            let mut system = 0;
            let configured = (|| -> Result<()> {
                ok(SetProcessAffinityMask(pi.hProcess, mask as usize))?;
                ok(GetProcessAffinityMask(
                    pi.hProcess,
                    &mut actual,
                    &mut system,
                ))?;
                ensure!(
                    actual == mask as usize,
                    "Windows overrode the selected CPUs. Check the parent job limits."
                );
                ensure!(
                    ResumeThread(thread.as_raw_handle()) == 1,
                    "Cannot resume the configured worker."
                );
                Ok(())
            })();
            if let Err(err) = configured {
                TerminateProcess(pi.hProcess, 1);
                WaitForSingleObject(pi.hProcess, 10000);
                return Err(err);
            }
        }
        process
    };
    let (tx, events) = mpsc::sync_channel(128);
    let child = Process {
        pid: pi.dwProcessId,
        handle,
        send: Box::new(send),
        guard: None,
        events,
    };
    relay(reader, tx)?;
    Ok(child)
}

fn relay(reader: impl Read + Send + 'static, tx: mpsc::SyncSender<String>) -> Result<()> {
    std::thread::Builder::new().spawn(move || {
        let mut r = BufReader::new(reader);
        loop {
            let mut line = String::new();
            if r.by_ref().take(257).read_line(&mut line).is_err()
                || line.len() > 256
                || !line.ends_with('\n')
                || tx.send(line.trim_end().to_string()).is_err()
            {
                break;
            }
        }
    })?;
    Ok(())
}

/// Own exactly one process and its private CUDA pipes. Other workers and
/// the replaceable scheduler can't access either end of these handles.
pub fn guard(msg: &str) -> Result<()> {
    let (a, plan, limits, pins): (App, groups::Placement, Vec<u64>, u64) =
        serde_json::from_str(msg)?;
    catalog::validate(&a, false)?;
    let mut app = launch_native(&a, &plan, &limits, pins)?;
    session::ready(app.pid)?;
    let mut send = std::mem::replace(&mut app.send, Box::new(std::io::sink()));
    std::thread::Builder::new().spawn(move || {
        let _ = std::io::copy(&mut std::io::stdin().lock(), &mut send);
        // EOF closes the gate's input. The app cannot receive new grants.
    })?;
    while let Ok(event) = app.events.recv() {
        writeln!(std::io::stdout(), "{event}")?;
    }
    Ok(())
}

pub fn launch(a: &App, plan: &groups::Placement, limits: &[u64], pins: u64) -> Result<Process> {
    let (mut guard, pid, birth) =
        session::custodian(Command::new(env::current_exe()?), &(a, plan, limits, pins))?;
    // The custodian retains the original handle until the gate disconnects.
    let h = unsafe {
        OpenProcess(
            PROCESS_TERMINATE | PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | PROCESS_SYNCHRONIZE,
            0,
            pid,
        )
    };
    ensure!(!h.is_null(), "Missing application handle.");
    let handle = unsafe { OwnedHandle::from_raw_handle(h) };
    ensure!(
        host::started(pid) == Some(birth),
        "Stale application handle."
    );
    let (tx, events) = mpsc::sync_channel(128);
    relay(guard.0.stdout.take().unwrap(), tx)?;
    let send = Box::new(guard.0.stdin.take().unwrap());
    Ok(Process {
        pid,
        handle,
        events,
        send,
        guard: Some(guard),
    })
}
