use super::*;
const MIB: usize = 1 << 20;
pub fn inventory(base: &Path) -> Result<(V, String)> {
    let path = base.join("manifest.json");
    ensure!(!path.is_symlink(), "Invalid manifest link.");
    let bytes = read_limited(&path)?;
    let manifest: V = serde_json::from_slice(&bytes)?;
    let parent = base.canonicalize()?;
    let files = manifest["files"].as_object().context("Invalid manifest.")?;
    ensure!(
        manifest["schema"] == 1 && !files.is_empty(),
        "Invalid package."
    );
    for (name, digest) in files {
        ensure!(
            Path::new(name)
                .components()
                .all(|c| matches!(c, std::path::Component::Normal(_))),
            "Invalid package path."
        );
        ensure!(
            !base.join(name).is_symlink()
                && base.join(name).canonicalize()?.starts_with(&parent)
                && sha(&fs::read(base.join(name))?) == *digest,
            "Damaged package file."
        );
    }
    Ok((manifest, sha(&bytes)))
}
pub fn verify() -> Result<V> {
    let base = root()?;
    let (manifest, digest) = inventory(&base)?;
    for name in [
        format!("build/vramshift-policy{}", env::consts::EXE_SUFFIX),
        format!("vramshiftctl{}", env::consts::EXE_SUFFIX),
        String::from(if cfg!(windows) {
            "build/nvsb-apps.dll"
        } else {
            "build/libnvsb.so"
        }),
    ] {
        ensure!(
            manifest["files"][&name].is_string(),
            "Incomplete runtime manifest."
        );
    }
    let mut p = policy::Policy::new()?;
    ensure!(p.call("budget 8 9 10 9 9 10")? == "1", "Invalid Lean build");
    ensure!(
        p.call("pick 3 3000 0 video/60000 llm/500")? == "1",
        "Policy fairness check failed."
    );
    p.authorize(3, 4)?;
    ensure!(p.call("group 3 2")? == "0", "Group overlap was accepted.");
    p.claim(3)?;
    p.restart_test()?;
    ensure!(p.call("claim image")? == "denied", "Duplicate grant");
    p.ack("departed", 3)?;
    let native = base.join(if cfg!(windows) {
        "build/nvsb-apps.dll"
    } else {
        "build/libnvsb.so"
    });
    unsafe {
        let _lib =
            libloading::Library::new(native).context("Cannot load the CUDA runtime component.")?;
    }
    Ok(
        json!({"schema":1,"revision":manifest["revision"],"manifest_sha256":digest,"test":"offline","os":host::OS,"passed":false}),
    )
}
pub fn require_idle(hw: &V) -> Result<()> {
    if let Some(cards) = hw["cards"].as_array() {
        for card in cards {
            require_idle(card)?;
        }
        return Ok(());
    }
    ensure!(
        hw["free"].as_u64().is_some_and(|x| x >= 1500)
            && hw["usage"].as_u64().is_some_and(|x| x <= 20),
        "GPU is busy. Retry below 20% load with 1500 MiB free."
    );
    Ok(())
}
pub fn check(args: &[String]) -> Result<V> {
    let t = Instant::now();
    let mut gpu = false;
    let mut rounds = 3u32;
    let mut duration = 0u64;
    let mut report = None;
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--gpu" => gpu = true,
            "--rounds" => rounds = it.next().context("Missing rounds")?.parse()?,
            "--duration-seconds" => duration = it.next().context("Missing duration")?.parse()?,
            "--report" => report = Some(PathBuf::from(it.next().context("Missing report path")?)),
            _ => bail!("Unknown check option"),
        }
    }
    ensure!(
        (1..=10000).contains(&rounds)
            && (duration == 0 || (cfg!(windows) && gpu && rounds > 1 && report.is_some())),
        "Invalid test parameters."
    );
    ensure!(
        !report.as_ref().is_some_and(|p| p.exists()),
        "Choose a new report path."
    );
    let _gpu_guard = if gpu {
        Some((lock("requests.lock")?, automatic::exclusive()?))
    } else {
        None
    };
    if duration > 0 {
        ensure!(
            !report.as_ref().unwrap().with_extension("stop").exists(),
            "Stop marker already present."
        );
    }
    let mut v = verify()?;
    let test = (|| -> Result<()> {
        if gpu {
            v["test"] = json!(if cfg!(windows) {
                "windows-live"
            } else {
                "linux-arena"
            });
            host::ensure_idle_lab()?;
            ensure!(
                session::snapshot()?["instances"] == json!({}),
                "Finish the active session first."
            );
            let hw = host::hardware()?;
            require_idle(&hw)?;
            v["hardware"] = json!({"vram_mib":hw["total"],"free_mib":hw["free"],"device":hw["device"],"driver":hw["driver"]});
            #[cfg(windows)]
            {
                v["result"] = windows::test(rounds, duration, report.as_deref(), None)?;
            }
            #[cfg(unix)]
            {
                v["result"] = arena(rounds, None)?;
            }
        }
        Ok(())
    })();
    v["passed"] = json!(test.is_ok());
    v["seconds"] = json!(t.elapsed().as_secs_f64());
    if let Some(path) = report {
        private_file(&path, &v)?
    }
    test?;
    Ok(v)
}
#[cfg(unix)]
pub fn arena(rounds: u32, mut progress: Option<&mut dyn FnMut(u8) -> Result<()>>) -> Result<V> {
    use std::io::{BufRead, BufReader};
    struct Peer {
        child: session::Owned,
        rx: std::sync::mpsc::Receiver<String>,
    }
    impl Peer {
        fn open(c: &mut Command) -> Result<Self> {
            let mut child = session::Owned(c.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?);
            let read = child.0.stdout.take().unwrap();
            let (tx, rx) = std::sync::mpsc::sync_channel(2);
            std::thread::spawn(move || {
                for s in BufReader::new(read).lines().map_while(Result::ok) {
                    if tx.send(s).is_err() {
                        break;
                    }
                }
            });
            Ok(Self { child, rx })
        }
        fn receive(&self) -> Result<String> {
            self.rx
                .recv_timeout(Duration::from_secs(60))
                .context("Worker disconnected or timed out.")
        }
        fn send(&mut self, cmd: &str) -> Result<String> {
            writeln!(self.child.0.stdin.as_mut().unwrap(), "{cmd}")?;
            self.receive()
        }
    }
    let mut p = Peer::open(Command::new(root()?.join("build/vramshift-policy")).arg("--managed"))?;
    let mut clients = vec![];
    for (i, name) in ["video", "llm", "image"].iter().enumerate() {
        let c = Peer::open(
            Command::new(env::current_exe()?)
                .env("LD_PRELOAD", root()?.join("build/libnvsb.so"))
                .args(["--worker", &rounds.to_string(), &[1, 3, 2][i].to_string()]),
        )?;
        let first = c.receive()?;
        let parts = first.split_whitespace().collect::<Vec<_>>();
        ensure!(
            parts.len() == 3 && parts[0] == "ready" && parts[2] == "8388608",
            "Invalid arena startup."
        );
        clients.push((name, parts[1].parse::<u64>()?, c));
    }
    if let Some(step) = &mut progress {
        step(3)?;
    }
    let mut epoch = 0;
    for round in 0..=rounds {
        if round == 2 {
            if let Some(step) = &mut progress {
                step(4)?;
            }
        }
        for (i, (name, va, c)) in clients.iter_mut().enumerate() {
            epoch += 1;
            let choice = ["video", "image llm", "image"][i];
            ensure!(
                p.send(&format!("grant {choice}"))? == format!("{name} {epoch}"),
                "Unexpected arena grant."
            );
            let mut line = c.send(&format!("go {epoch}"))?;
            loop {
                let parts = line.split_whitespace().collect::<Vec<_>>();
                if !matches!(parts.first(), Some(&"alloc" | &"free")) {
                    break;
                }
                ensure!(
                    parts.len() == 3 && parts[1] == epoch.to_string(),
                    "Stale allocation request."
                );
                let value = parts[2].parse::<u64>()?;
                let reply = p.send(&format!("{} {name} {epoch} {value}", parts[0]))?;
                if reply != "denied" {
                    let out = reply.split_whitespace().collect::<Vec<_>>();
                    let (action, n) = if parts[0] == "alloc" {
                        ("allocated", 3)
                    } else {
                        ("released", 2)
                    };
                    ensure!(
                        out.len() == n
                            && out[0] == action
                            && out[1..]
                                .iter()
                                .all(|v| matches!(v.parse::<usize>(),Ok(k) if k<=8*MIB&&k%256==0)),
                        "Invalid policy reply."
                    );
                }
                line = c.send(&reply)?;
            }
            let signal = if round == rounds {
                ensure!(
                    line == format!("freed {epoch}")
                        && c.receive()?.contains("\"result\":true")
                        && c.child.0.wait()?.success(),
                    "Arena readback failed."
                );
                "finished"
            } else {
                ensure!(
                    line == format!("saved {epoch} {va} 8388608"),
                    "Invalid save"
                );
                "saved"
            };
            ensure!(
                p.send(&format!("{signal} {name} {epoch}"))? == "ok",
                "Release refused."
            );
        }
    }
    Ok(
        json!({"grants":epoch,"switches":epoch-1,"checkpoints":rounds*3,"bytes":u64::from(rounds)*3*8*MIB as u64}),
    )
}
pub fn worker(args: &[String]) -> Result<V> {
    let rounds = args.first().context("Missing rounds")?.parse::<usize>()?;
    ensure!((1..=10000).contains(&rounds), "Invalid rounds");
    // All CUDA calls use the driver's extern-system ABI. The controller never
    // imports these functions. Only the isolated diagnostic workers do.
    unsafe {
        use libloading::Library;
        let d = Library::new(if cfg!(windows) {
            "nvcuda.dll"
        } else {
            "libcuda.so.1"
        })?;
        #[cfg(unix)]
        let m = Library::from(libloading::os::unix::Library::this());
        #[cfg(windows)]
        let m = &d;
        let init = d.get::<unsafe extern "system" fn(u32) -> i32>(b"cuInit")?;
        let retain = d.get::<unsafe extern "system" fn(*mut usize, i32) -> i32>(
            b"cuDevicePrimaryCtxRetain",
        )?;
        let set = d.get::<unsafe extern "system" fn(usize) -> i32>(b"cuCtxSetCurrent")?;
        let mut ctx = 0;
        ensure!(
            init(0) == 0 && retain(&mut ctx, 0) == 0 && set(ctx) == 0,
            "CUDA initialization failed"
        );
        #[cfg(unix)]
        return arena_worker(
            &d,
            &m,
            rounds,
            args.get(1).context("Missing layout")?.parse()?,
        );
        #[cfg(windows)]
        {
            let alloc =
                m.get::<unsafe extern "system" fn(*mut u64, usize) -> i32>(b"cuMemAlloc_v2")?;
            let info = m.get::<unsafe extern "system" fn(*mut usize, *mut usize) -> i32>(
                b"cuMemGetInfo_v2",
            )?;
            let write = d.get::<unsafe extern "system" fn(u64, *const u8, usize) -> i32>(
                b"cuMemcpyHtoD_v2",
            )?;
            let copy =
                d.get::<unsafe extern "system" fn(*mut u8, u64, usize) -> i32>(b"cuMemcpyDtoH_v2")?;
            let lookup = d.get::<unsafe extern "system" fn(
                *const i8,
                *mut *mut std::ffi::c_void,
                i32,
                u64,
                *mut i32,
            ) -> i32>(b"cuGetProcAddress_v2")?;
            let mut ptr = std::ptr::null_mut();
            let mut status = -1;
            ensure!(
                lookup(c"cuMemcpyDtoH".as_ptr(), &mut ptr, 7000, 2, &mut status) == 0
                    && status == 0
                    && !ptr.is_null(),
                "Missing per-thread readback."
            );
            let local: unsafe extern "system" fn(*mut u8, u64, usize) -> i32 =
                std::mem::transmute(ptr);
            let mut n = 0;
            let count = d.get::<unsafe extern "system" fn(*mut i32) -> i32>(b"cuDeviceGetCount")?;
            ensure!(
                count(&mut n) == 0
                    && (1..=64).contains(&n)
                    && env::var("NVSB_GPU_IDS")?.split(',').count() == n as usize,
                "CUDA group size changed."
            );
            // Split exactly 8 MiB across every visible GPU. Check each
            // context and pointer again after every whole-process restore.
            let mut buffers = Vec::new();
            for ordinal in 0..n {
                if ordinal > 0 {
                    ensure!(
                        retain(&mut ctx, ordinal) == 0 && set(ctx) == 0,
                        "CUDA context unavailable."
                    );
                }
                let base = 8 * MIB / n as usize;
                let len = base + usize::from((ordinal as usize) < 8 * MIB % n as usize);
                let mut ptr = 0;
                ensure!(alloc(&mut ptr, len) == 0, "CUDA allocation failed");
                let mut src = vec![0u8; len];
                getrandom::fill(&mut src)
                    .map_err(|_| anyhow::anyhow!("Cannot initialize test input."))?;
                ensure!(write(ptr, src.as_ptr(), len) == 0, "CUDA write failed");
                let (mut left, mut total) = (0, 0);
                ensure!(
                    info(&mut left, &mut total) == 0
                        && total == 256 * MIB
                        && left <= total - len
                        && left >= 248 * MIB,
                    "Incorrect memory view."
                );
                let mut out = vec![0; len];
                ensure!(
                    copy(out.as_mut_ptr(), ptr, len) == 0 && out == src,
                    "Initial CUDA output mismatch."
                );
                buffers.push((ctx, ptr, src, out));
            }
            let dir = Path::new(args.get(1).context("Missing directory")?);
            fs::File::create_new(dir.join("ready"))?;
            for i in 0..rounds {
                while !dir.join(i.to_string()).is_file() {
                    std::thread::sleep(Duration::from_millis(10));
                }
                let read = if i % 2 == 0 { local } else { *copy };
                for (context, pointer, input, out) in &mut buffers {
                    out.fill(0);
                    ensure!(
                        set(*context) == 0
                            && read(out.as_mut_ptr(), *pointer, out.len()) == 0
                            && out == input,
                        "CUDA readback mismatch after restore {i}."
                    );
                }
                fs::File::create_new(dir.join(format!("{i}.pass")))?;
            }
            loop {
                std::thread::park()
            }
        }
    }
}
/// Runs in an isolated client after cuCtxSetCurrent. Resolve allocation and
/// synchronization via the process to exercise the preloaded arena, and all
/// other operations from the CUDA library. All buffers outlive their copies.
#[cfg(unix)]
unsafe fn arena_worker(
    d: &libloading::Library,
    m: &libloading::Library,
    rounds: usize,
    first: usize,
) -> Result<V> {
    use std::ffi::c_void;
    type Ptr = *mut c_void;
    type Launch = unsafe extern "C" fn(
        Ptr,
        u32,
        u32,
        u32,
        u32,
        u32,
        u32,
        u32,
        Ptr,
        *mut Ptr,
        *mut Ptr,
    ) -> i32;
    ensure!((1..=3).contains(&first), "Invalid layout");
    let get_info =
        m.get::<unsafe extern "C" fn(*mut usize, *mut usize) -> i32>(b"cuMemGetInfo_v2")?;
    let alloc = m.get::<unsafe extern "C" fn(*mut u64, usize) -> i32>(b"cuMemAlloc_v2")?;
    let free = m.get::<unsafe extern "C" fn(u64) -> i32>(b"cuMemFree_v2")?;
    let sync = m.get::<unsafe extern "C" fn() -> i32>(b"cuCtxSynchronize")?;
    let load = d.get::<unsafe extern "C" fn(*mut Ptr, *const i8) -> i32>(b"cuModuleLoadData")?;
    let function =
        d.get::<unsafe extern "C" fn(*mut Ptr, Ptr, *const i8) -> i32>(b"cuModuleGetFunction")?;
    let launch = d.get::<Launch>(b"cuLaunchKernel")?;
    let write = d.get::<unsafe extern "C" fn(u64, *const u8, usize) -> i32>(b"cuMemcpyHtoD_v2")?;
    let read = d.get::<unsafe extern "C" fn(*mut u8, u64, usize) -> i32>(b"cuMemcpyDtoH_v2")?;
    let unload = d.get::<unsafe extern "C" fn(Ptr) -> i32>(b"cuModuleUnload")?;
    let release = d.get::<unsafe extern "C" fn(i32) -> i32>(b"cuDevicePrimaryCtxRelease_v2")?;
    let (mut module, mut kernel) = (std::ptr::null_mut(), std::ptr::null_mut());
    let ptx = concat!(include_str!("invert.ptx"), "\0");
    ensure!(
        load(&mut module, ptx.as_ptr().cast()) == 0
            && function(&mut kernel, module, c"invert".as_ptr()) == 0,
        "Cannot load arena kernel."
    );
    let info = |remaining: usize| -> Result<()> {
        let (mut left, mut total) = (0, 0);
        ensure!(
            get_info(&mut left, &mut total) == 0 && total == 8 * MIB && left == remaining,
            "Incorrect memory view."
        );
        Ok(())
    };
    let allocate = |n, rc| -> Result<u64> {
        let mut p = 0;
        ensure!(alloc(&mut p, n) == rc, "Unexpected allocation result.");
        Ok(p)
    };
    info(8 * MIB)?;
    allocate(0, 1)?;
    allocate(8 * MIB + 1, 2)?;
    let sizes = [first, 2, 4 - first, 2].map(|x| x * MIB);
    let mut buffers = [0u64; 4];
    for i in 0..4 {
        buffers[i] = allocate(sizes[i], 0)?;
        ensure!(
            buffers[i] == buffers[0] + sizes[..i].iter().sum::<usize>() as u64,
            "Bad initial placement."
        );
    }
    info(0)?;
    allocate(1, 2)?;
    ensure!(
        free(buffers[0] + 1) == 1
            && free(buffers[0] + 256) == 1
            && free(buffers[1]) == 0
            && free(buffers[1]) == 1
            && free(buffers[3]) == 0,
        "Invalid free acceptance."
    );
    info(4 * MIB)?;
    allocate(3 * MIB, 2)?;
    info(4 * MIB)?;
    let small = allocate(257, 0)?;
    let rest = allocate(2 * MIB - 512, 0)?;
    ensure!(
        small == buffers[1] && rest == small + 512,
        "Invalid alignment."
    );
    info(2 * MIB)?;
    ensure!(free(small) == 0 && free(rest) == 0, "Free failed.");
    for i in [1, 3] {
        ensure!(
            allocate(sizes[i], 0)? == buffers[i],
            "Gaps did not coalesce."
        );
    }
    info(0)?;
    let mut data = vec![];
    for (i, &n) in sizes.iter().enumerate() {
        let mut bytes = vec![0u8; n];
        getrandom::fill(&mut bytes)
            .map_err(|_| anyhow::anyhow!("Cannot initialize test input."))?;
        ensure!(
            write(buffers[i], bytes.as_ptr(), n) == 0,
            "CUDA write failed."
        );
        data.push(bytes);
    }
    let mut out = vec![0; 3 * MIB];
    for _ in 0..rounds {
        for i in 0..4 {
            let mut arg = std::ptr::addr_of_mut!(buffers[i]).cast::<c_void>();
            ensure!(
                launch(
                    kernel,
                    (sizes[i] / 1024) as u32,
                    1,
                    1,
                    256,
                    1,
                    1,
                    0,
                    std::ptr::null_mut(),
                    &mut arg,
                    std::ptr::null_mut()
                ) == 0,
                "Kernel launch failed."
            );
        }
        ensure!(sync() == 0, "Checkpoint failed.");
        info(0)?;
        for i in 0..4 {
            data[i].iter_mut().for_each(|b| *b = !*b);
            ensure!(
                read(out.as_mut_ptr(), buffers[i], sizes[i]) == 0 && out[..sizes[i]] == data[i],
                "Incorrect readback."
            );
        }
        ensure!(free(buffers[1]) == 0, "Free after restore failed.");
        info(sizes[1])?;
        ensure!(
            allocate(sizes[1], 0)? == buffers[1]
                && write(buffers[1], data[1].as_ptr(), sizes[1]) == 0,
            "Restored allocation address changed."
        );
    }
    for i in [2, 0, 3, 1] {
        ensure!(free(buffers[i]) == 0, "Arena release failed.");
    }
    info(8 * MIB)?;
    ensure!(
        unload(module) == 0 && release(0) == 0,
        "CUDA cleanup failed."
    );
    Ok(json!(true))
}
