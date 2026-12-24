# Linux desktop and hardware check

## Automatic sharing

**Source builds after alpha.4** can switch between already running CUDA applications. Use a trusted kit in a stable location on native x86-64 Linux. Leave the GPU idle for the first check. Open **VRAMShift** and wait for all five steps to pass, or follow the [headless setup](#ssh-and-boot-services). Automatic sharing turns on unless you previously opted out.

1. For desktop apps, sign out and back in. Open your apps normally. Check **Applications** or run `./vramshiftctl auto status`. Set a higher priority by executable name before launching your LLM if you want longer turns.
2. With one server idle, send a request to the other. A successful handoff shows **In system RAM** for the first server. Its next request should increase the GPU turn count without changing its PID.
3. If the app never appears, check the launcher’s environment. VRAMShift installs a systemd `environment.d` file and a shell session file under your account. For LightDM with the default config location it also creates `~/.xprofile` if absent. Existing profile files are preserved. In a terminal that did not inherit the settings, run `. "${XDG_CONFIG_HOME:-$HOME/.config}/vramshift-auto/session.sh"` and open both apps from that terminal. The session file exists after persistent live sharing is enabled.
4. Turn off **Automatic GPU sharing** before removing or moving the kit. Existing clients finish with their original settings. Sign out again to clear the inherited environment.

### SSH and boot services

A graphical login and an open tray are optional. Run `./install` from the unpacked kit as the user who owns the apps. With the GPU idle, run the following commands from the installed kit, normally `~/.local/share/vramshift/current`.

```sh
./vramshiftctl check-gpu
./vramshiftctl auto enable
systemctl --user daemon-reload
./vramshiftctl auto status
```

| How the app starts | What to configure |
| --- | --- |
| User service (`systemctl --user`) | New services inherit the settings from `~/.config/environment.d/90-vramshift.conf`. To start enabled user units at boot before login, an administrator can run `loginctl enable-linger USER`. This also keeps the user manager running after logout. |
| SSH using Bash | Run `./vramshiftctl auto ssh enable` once as that user, then open a new connection. It adds a labeled block at the start of your existing `~/.bashrc` so remote commands work even before the usual noninteractive return. It only runs for SSH. The default config folder is required. |
| Other shells or custom login scripts | Source `~/.config/vramshift-auto/session.sh` before starting the app, or use `./vramshift-run PROGRAM ARG...`. |
| System service (`systemctl`) | Run the workload as the enrolled account with `User=`. Prefix that service’s command with the absolute path to `vramshift-run` as shown below. System services have their own environment. |

For a system unit running a CUDA server under a dedicated account, adapt this fragment to the account and existing command. Keep all service options and app arguments. The wrapper runs under the service user, preserves the command’s PID and arguments and refuses to launch as root.

```ini
[Service]
User=alice
ExecStart=/home/alice/.local/share/vramshift/current/vramshift-run /opt/llama/llama-server -m /models/qwen.gguf
```

Do not point a root service at files in a user’s home. Use the wrapper for a user service too if it sets its own `LD_LIBRARY_PATH`. The account settings preserve existing loader paths and profiler choices. The wrapper can prepend the CUDA directory to an app-specific search path. Processes started before enrollment keep their original environment.

After launching your apps, run `./vramshiftctl auto status` and verify their PIDs and turns. To undo Bash enrollment, run `./vramshiftctl auto ssh disable`. Turning sharing off removes VRAMShift’s session file, leaving the optional Bash block inactive. Run `systemctl --user daemon-reload` to refresh future user services. If you enabled lingering solely for these workloads, `loginctl disable-linger USER` restores normal logout behavior.

### How live switching works

The login setting supplies `CUDA_INJECTION64_PATH` and prepends a directory containing only the kit’s `libcuda.so.1` to `LD_LIBRARY_PATH`. That library forwards public compute calls to the installed driver and preserves versioned and per-thread entry points. The [gate](../experiment/linux_gate.h) covers the public CUDA 13.2 compute ABI. An unfamiliar compute pointer returned by the driver prevents live switching. The scheduler blocks new calls before asking the driver to checkpoint the current process. It keeps the GPU lease until the driver confirms the save. A waiting call can proceed once the process reacquires its lease and the driver confirms that it is running again.

Live switching needs one visible GPU, a checkpoint-capable NVIDIA driver and a supported driver library location under `/lib/x86_64-linux-gnu`, `/usr/lib64` or `/usr/lib`. The scheduler checks for available system RAM above the card’s capacity plus 2 GiB before a save. Allow more for other applications and any container limits. With an unrecognized driver location, the kit can still queue launches. During graph capture the app keeps its turn. Unsupported operations such as host callbacks, CUDA IPC or managed allocations can keep it resident until exit.

Two stable clients can [remain resident together](experiments/38-automatic.md#keeping-a-warm-pair-resident) after two measured exclusive turns each. Missing NVIDIA management telemetry leaves ordinary exclusive switching in place. No model configuration is required.

Keep profilers, graphics interop, custom driver loaders, preloaded libraries, multi-GPU clients and privileged services outside this test. An application that bypasses the normal CUDA entry points may bypass scheduling. The [mid-render test](verification.md#linux-mid-render-test) explains what was verified on real hardware.

## Launch local servers

From the same environment that will run the launcher, run the intended `llama-server --list-devices`. Confirm that it lists the expected CUDA device. A server can answer on CPU even when `nvidia-smi` works. If the list is empty or startup reports `CUDA GetState failed (3)`, check the CUDA backend library dependencies and the original launcher’s `LD_LIBRARY_PATH`. Restore only trusted library directories for that app. A desktop shortcut may have a different environment from your shell. Repeat the device check and verify an actual GPU handoff.

Use a native x86-64 Linux desktop with a working NVIDIA driver, GTK 3, WebKitGTK 4.1, Ayatana AppIndicator and nvidia-smi. CI builds the desktop and injected libraries on Ubuntu 22.04 for glibc 2.35 compatibility. Check your version with `getconf GNU_LIBC_VERSION`. For older builds, run `ldd ./VRAMShift ./vramshiftctl ./build/*.so` on a trusted extracted kit. A missing library in an injected module can prevent launch even when the CLI starts. Use the checksums below before running it.

Run `./VRAMShift` in the extracted directory or `./install` to create a per-user Applications shortcut. Reopen the launcher to show the window on desktops without a tray indicator. Exit the launcher and stop the test apps before changing versions. Run `./install rollback` to return to the previous version or `./install unlink` to remove the menu entry. The version folders remain under ~/.local/share/vramshift by default. Catalog and diagnostics stay in ~/.config/vramshift.

For the released alpha.4 desktop, click **Add app** for each server. Choose its actual executable and working folder. Use your own absolute paths and unused loopback ports. A minimal pair follows.

| Integration | Executable | Example arguments |
| --- | --- | --- |
| llama.cpp | llama-server | -m /models/qwen.gguf --host 127.0.0.1 --port 28453 -ngl 99 -c 2048 -np 1 --slots |
| ComfyUI | The ComfyUI virtual environment's Python | main.py --listen 127.0.0.1 --port 28454 --disable-all-custom-nodes --disable-async-offload --disable-pinned-memory --preview-method none |

Set the ComfyUI working folder to the directory containing main.py. Isolate tests with separate --user-directory, --temp-directory and --output-directory arguments. Use --extra-model-paths-config to reference local model files. Configure any required runtime library paths on the row. No models or CUDA toolkit are distributed in the kit.

The guardian starts the server with a small child-only shared library. The library counts completed socket reads on the configured port and waits before returning a read to a parked server. It never inspects the bytes. The client keeps its usual URL. Any request, including a health poll, can trigger a restore. Avoid constant polling. The guardian checks /slots or /queue before checkpointing. By default, the launcher waits for current work to finish. A busy server can refuse a new launch. Clients still need sufficient timeouts.

A direct request to an unguarded parked llama.cpp process failed on the test driver. The launcher therefore requires a successful readiness read through the gate. Static linking, alternative receive APIs, worker replacement, multiple CUDA children, profiler injection and direct attachment to existing processes are outside this pilot. An idle check cannot make every future receive path safe. Use a disposable session.

## Experimental render interruption

A higher-priority llama.cpp request can pause a ComfyUI image or video job and return the GPU to that same job automatically. Use [alpha.2 or a newer verified build](agents.md#check-a-package). Try this with disposable work first. We have tested one GPU and driver combination.

Give llama.cpp higher priority. On the shared ComfyUI row, enable **Let higher-priority llama.cpp requests pause and resume this render** in Edit. For a CLI update use `{"LinuxPreempt":"true"}` on that row. Set it to `"false"` to remove the setting before using the same profile with an older build. Changes take effect on next launch. Start both rows before submitting work. Confirm `linux_preempt` in `status`. If `resume_pending` is true, leave the job alone while it waits for its GPU turn.

When the selected request comes from a higher-priority llama.cpp server, the guardian checks the running grant and epoch with [Lean](../VRAMShift/Desktop.lean). It closes the receive gate before requesting a CUDA checkpoint. The 1.8 second timeout covers [driver lock acquisition](https://docs.nvidia.com/cuda/cuda-driver-api/structCUcheckpointLockArgs.html) only. Work already submitted can take time to drain. The guardian marks the interrupted job as waiting to resume, even with no new network reads. A busy stop is refused. It reopens the gate after a verified restore and admission or after a failed save with a verified running state. Unknown driver states keep the gate closed.

The [package test](../packaging/linux_resume_smoke.py) uses a simulated driver, real loopback sockets, the Rust guardian and the compiled Lean policy. It exercises a timeout, three consecutive interruptions, automatic resume without client polls, and stop refusals. Lean checks the decision given host observations. It cannot establish the accuracy of those observations or guarantee driver progress.

### CUDA Unified Memory for llama.cpp

Try this **opt-in pilot** if short replies interrupt local renders. VRAMShift still picks the active app. NVIDIA decides which managed pages of the idle LLM need to leave VRAM. The renderer uses the usual driver checkpoint. [Before and after on an 8 GiB laptop](experiments/19-unified-memory.md)

1. Use a build with `build/managed.so`, one NVIDIA GPU on native Linux, concurrent managed access, CUDA checkpoint lock support and a dynamically linked CUDA build of [llama.cpp with Unified Memory support](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md#unified-memory). Start with one context and `--slots`. The tested build used one parallel slot.
2. With the **shared llama.cpp row** stopped, choose **Edit → Use CUDA Unified Memory**. For the CLI, add `VRAMSHIFT_CHECKPOINT=managed` on its own line in `Variables`. The controller sets `GGML_CUDA_ENABLE_UNIFIED_MEMORY=1` in the child. Remove any inherited copy before using ordinary checkpoints. Keep custom streaming storage and file backing off this row.
3. To ask questions during a render, set a higher priority for llama.cpp and enable [interruption](#experimental-render-interruption) on the separate ComfyUI row. Start both. Confirm `managed_memory: true` on the running LLM in `vramshiftctl status`. Run the [control and interrupted workflow](#native-image-and-video-results) with your installed models.
4. To revert, stop the LLM when idle, clear the checkbox or remove both managed memory variables if present and start it again. Clear any inherited setting in the launch environment too.

The controller requires an observed global managed allocation of at least 1 MiB, a supported driver and an active receive gate. A missing signal blocks startup. A fragmented idle probe or competing read defers handoff. Continuous polling can therefore delay a switch. The pilot assumes one allocation context and no independent background CUDA submissions after the server reports idle.

**What the app sees.** A discrete 8 GiB GPU still reports its device capacity. VRAMShift does not add all system RAM to that value. On supported native Linux systems, [CUDA can oversubscribe VRAM](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/unified-memory.html#gpu-memory-oversubscription) for managed allocations. An app can still limit its own allocations or offload layers based on a preflight check. [Current llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/ggml/src/ggml-cuda/ggml-cuda.cu#L3184-L3215) can use available Linux system memory as its free-memory estimate when unified memory is enabled. That behavior depends on the app build.

CUDA can leave ordinary device allocations, workspaces and context memory resident. Allow headroom for these and for the next model. If your renderer runs out of memory or completion slows down, return to the default and compare using the same inputs.

### When the apps can already run together

If both apps can complete work together and you do not need priority scheduling, try **Launch mode → Standalone** for both rows. In that mode the llama.cpp checkbox sets only `GGML_CUDA_ENABLE_UNIFIED_MEMORY=1`. Leave it off for a plain baseline. Shared mode uses the guarded setting above. Switching launch modes changes the variable behind the checkbox. Neither mode changes the renderer’s allocator.

Compare using the [concurrent test](test-your-stack.md#run-once). On the [tested small model pair](experiments/19-unified-memory.md#when-the-apps-can-run-concurrently) both standalone settings finished sooner than taking turns. Workloads that compete for the same VRAM or require predictable priority can still benefit from scheduled handoffs.

### Experimental managed allocation for standalone apps

For an existing standalone app that calls the dynamic CUDA runtime, try `VRAMSHIFT_ALLOCATOR=managed` in that row's **Environment variables**. Use a disposable profile first. The kit checks its library manifest before launch. Keep other preload and CUDA injection libraries disabled. The kit path must contain no spaces or colons.

The opt-in library redirects ordinary `cudaMalloc` calls of at least 1 MiB to `cudaMallocManaged` when exactly one visible GPU reports concurrent managed access. Smaller allocations and unsupported devices keep ordinary allocation. CUDA decides where pages reside. Allocation failures propagate to the app. The original `cudaFree` works for both kinds.

Use this only for apps that tolerate managed pointers. CUDA IPC, memory export, device-only pointer assumptions, graph capture, static linking, async pools and direct driver allocations are outside this experiment. The setting affects the launched process and can propagate to child processes. A successful launch alone does not establish that the app made an eligible call. Verify pointer types and compare real output. [Probe and measurements](experiments/20-adaptive.md)

Standalone keeps the app outside the shared scheduler. For a scheduled llama.cpp process use the [managed handoff](#cuda-unified-memory-for-llamacpp) instead. To roll back, remove the variable and relaunch the app.

### Experimental streaming storage

By default the NVIDIA driver stores each process checkpoint. On a disposable shared Linux row, set `VRAMSHIFT_CHECKPOINT=stream` under **Edit → Environment variables** to test [CUDA 13.5 custom storage](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__CHECKPOINT.html). This requires compatible driver symbols, exactly one visible device, and extra GPU memory for the controller's primary context. It does not enable render interruption by itself. Leave it unset for the native results below.

The controller copies 2 MiB chunks through two pinned buffers, skips storage for all-zero data and reads every restored byte back before completing the operation. The driver still checkpoints an entire process. There is no partial release of a checkpoint or early admission of a second worker. A protocol failure can leave the app locked. Use disposable work and keep enough RAM for the full checkpoint. Remove the setting and relaunch to go back to driver storage.

For optional file backing add `VRAMSHIFT_BACKING_FILE=/absolute/path/model.gguf` on that same row. Use an existing regular file with [fs-verity](https://docs.kernel.org/filesystems/fsverity.html) enabled, 2 MiB to 64 GiB. An ordinary writable file is rejected. VRAMShift never enables verity or changes the file. Below `VRAMSHIFT_BACKING_FREE_MIB` (default 8192) a background search can replace whole identical chunks with offsets. Restore waits for cancellation and uses two bounded read queues.

**Validation so far.** The package exercises the full protocol with a simulated driver. A [real CUDA buffer test](experiments/17-stream.md#linux-coverage) passed on an RTX 4090 under WSL2. That driver rejected process locking. Native Linux app handoffs with custom storage still need hardware testing.

### Native image and video results

On **21 December 2026**, the [attested main build](https://github.com/Syraxius/vramshift-unified-memory/actions/runs/50723618294) at `2b5ef67` answered three requests during each of four renders. **All 12 answers finished before the next milestone or the end of sampling.** Both servers kept their original process and instance IDs. Every reply and decoded output matched the corresponding uninterrupted control.

| Workflow and request steps | Time to first token, deferred | Time to first token, interrupted | Total, deferred | Total, interrupted A / B |
| --- | ---: | ---: | ---: | ---: |
| [Qwen Image 2.1](../workflows/qwen.json) · 2, 4, 6 of 8 | 8.23–17.61 s | 2.34–2.40 s | [40.06 s](../evidence/linux-interrupt-4070/qwen-0.json) | [47.00 s](../evidence/linux-interrupt-4070/qwen-1.json) / [42.49 s](../evidence/linux-interrupt-4070/qwen-2.json) |
| [Wan 2.1 1.3B](../workflows/wan-4070.json) · 5, 20, 35 of 50 | 5.97–10.41 s | 2.49–2.52 s | [15.35 s](../evidence/linux-interrupt-4070/wan-0.json) | [26.44 s](../evidence/linux-interrupt-4070/wan-1.json) / [26.50 s](../evidence/linux-interrupt-4070/wan-2.json) |

Use interruption when an answer is worth extending the render. When all replies could wait, batching finished sooner. **Both modes used VRAMShift.** Each workflow had one sequential control followed by two interrupted runs. First-token time starts at the requested sampler step, including any wait. Total time runs from submission through render completion and the last reply. It excludes server startup, the LLM warmup, output verification and cleanup. Model loading and filesystem cache state can affect elapsed time. These are small samples.

Each interrupted report records 12 ordered operations. For each request the driver saved ComfyUI, restored llama.cpp, saved llama.cpp and restored ComfyUI. The client followed sampler events on one WebSocket without polling the job or resubmitting it. The nine 320×192 video frames and the 640×512 still were compared by dimensions and decoded RGBA bytes. The control uses the same managed servers with replies deferred until after the render. It does not test an unmanaged launch.

In a [separate Wan run](../evidence/linux-interrupt-4070/wan-pressure.json), an independent PyTorch process held a 256 MiB byte tensor filled with 27. Free VRAM dropped from 7,729 to 7,319 MiB including overhead. A Stop targeting the interrupted ComfyUI instance was refused while it waited to resume. Three handoffs completed, all frames and replies matched the control, and every tensor byte still equalled 27. This modest load leaves severe memory pressure and driver failures untested.

**Reproduce the measurements.** Use native Linux Mint 22.3, kernel 7.0.0-44-generic, an RTX 4070 Laptop GPU with 8,188 MiB, driver 595.112.07, 31,708 MiB of host RAM and no swap. The test used llama.cpp b13533 with Qwen3 4B Q4_K_M, a 2,048-token context and one slot. ComfyUI ran at `d165b10a4d38dd71a2e3202429fe8ce187b2cfb5` with PyTorch 2.11.0+cu128. The packaged controller manifest SHA-256 was `e074f7da4906e4621116b871779f678e36ef7eea90bf46bc8cd9c10d050ea95a`.

Use the flags above and give the two stopped test rows IDs `q` and `img` in a dedicated profile, or substitute your IDs. The [stack checker](test-your-stack.md) starts llama.cpp first, warms it up, starts ComfyUI, disables prompt caching and requests up to eight greedy tokens per reply. With the same profile and working directory, run the following from the checkout using Bash. For Qwen, substitute `workflows/qwen.json`, steps `2 4 6` and new report names. Review the graphs and local model paths first.

~~~bash
args=(--ctl ../VRAMShift-main/vramshiftctl --llm q --comfy img --workflow workflows/wan-4070.json --node 14 --steps 5 20 35)
python3 tools/check_stack.py "${args[@]}"
python3 tools/check_stack.py "${args[@]}" --run --report control.json
python3 tools/check_stack.py "${args[@]}" --run --mode interrupt --reference control.json --report interrupt-a.json
python3 tools/check_stack.py "${args[@]}" --run --mode interrupt --reference control.json --report interrupt-b.json
~~~

Replay the archived results without a GPU with `python3 tools/evaluate.py --os linux`. The pilot stays opt-in pending independent cards, drivers and longer jobs. The earlier idle tests below used a shorter Wan graph.

### Reproduce the laptop comparison

The test used llama.cpp b13533, Qwen3 4B Q4_K_M with a 2,048-token context, Qwen Image 2.1 at 640×512 with eight steps, and Wan 2.1 1.3B FP16 at 320×192 with nine frames and five steps. The [test](../tools/linux_pair.py) reads the two workflow files and hashes decoded RGB bytes. It checks the original worker IDs, short deterministic completions and an independent stop. The [two reports](../evidence/linux-pair-normal-4070.json) cover both [start orders](../evidence/linux-pair-reverse-4070.json). For the separate [standalone reference](../evidence/linux-solo-4070.json), the same two rows ran one at a time with Standalone enabled in a separate profile. The short reply and decoded RGB hashes matched both shared runs. This comparison covers these small workflows and this device only.

Use a dedicated XDG_CONFIG_HOME for the test. Make a separate copy of a two-row catalog and give the llama and ComfyUI rows IDs q and img inside that copy. Start with both rows stopped. Use Python with Pillow for this harness.

~~~sh
export XDG_CONFIG_HOME="$PWD/test-profile"
python3 -B tools/linux_pair.py --kit /path/to/vramshift-linux-x64 --out linux-pair-normal.json
python3 -B tools/linux_pair.py --kit /path/to/vramshift-linux-x64 --out linux-pair-reverse.json --reverse
~~~

For a larger card, follow the [native Linux continuation](alpha.md#native-linux-continuation-on-the-larger-desktop).

### Incoming work during generation

The [overlap test](../tools/linux_overlap.py) observed an active ComfyUI queue twice, one second apart, then sent a completion request directly to parked llama.cpp. The [response arrived 14.471 seconds later](../evidence/linux-overlap-4070.json), including a 592 ms llama.cpp restore. Both server instances survived. All nine frames and the completion matched the two-order run. This is a single wait measurement. A longer render can exceed a client's timeout. Run with the same isolated profile, --kit, --reference linux-pair-normal.json and a new --out path.

### Native Basalt pilot

One [Basalt to llama.cpp round trip](../evidence/linux-basalt-4070.json) passed on the same laptop. The tested binary was Basalt RTX40 v0.3.10 for Linux x64 with CUDA 13 runtime libraries. The local Qwen4 35B A3B Unbound NVFP4 file had SHA-256 5cbfb2aba314fc95888a42e55f51942cabee3f11578f1cbbf7d2b26c0bf7f6ec. The engine reported 5.3 GiB on CUDA, 4.5 GiB in RAM and 9.8 GiB of experts on SSD. The test used a 23 GiB memory limit for its process group.

Select **Basalt bridge**, choose a Python interpreter with the upstream server dependencies and set the working folder to the extracted engine directory. The tested launch arguments were

~~~sh
-B serve/server.py --engine-bin /absolute/engine/bin/basalt --model /models/qwen.basalt --host 127.0.0.1 --port 28455 --alias test --resident-budget-gib 4 --max-context 1024 --vram-reserve-mib 768
~~~

Use a dedicated profile containing only this server with ID b and the llama.cpp server with ID q. Use distinct ports. Run the [Basalt harness](../tools/linux_basalt_pair.py) with --kit and --out as above. The guardian confirms that the configured server owns its port and has exactly one direct child matching bin/basalt --serve. The receive gate is on the server. The CUDA checkpoint belongs to that child. The test checks server instance tokens, a successful peer completion, a recorded Basalt restore and the same greedy completion digest before and after. It does not measure throughput or test DeepSeek. No automatic cache resizing is enabled.

## Synthetic hardware test

Use this kit to test one NVIDIA GPU with CUDA virtual memory management on x86-64 Linux. It runs the compiled Lean allocator, three isolated clients and a CUDA kernel. Each client gets four allocations in an 8 MiB arena. The test compares every byte after each checkpoint, then frees and reallocates a block. It uses the driver through process-global symbols. Linux llama.cpp and PyTorch may resolve CUDA functions differently.

## Run the packaged test

Download the Linux development artifact from a successful private Actions run. Extract the outer GitHub ZIP if present. Keep the tarball and checksum together. On dual boot, copy both to a Linux home directory so the binary and shell script can execute.

Use the Linux build on a compatible glibc system with the NVIDIA driver with nvidia-smi and libcuda.so.1. This kit needs no root access, CUDA toolkit, WSL or model files. The GPU test checks GPU 0 for at least 1,500 MiB free and at most 20% utilization.

```sh
sha256sum -c vramshift-linux-x64.tar.gz.sha256
tar -xzf vramshift-linux-x64.tar.gz
cd vramshift-linux-x64
./check
./check --gpu --report native-linux.json
```

The first command inside the directory verifies package hashes, loads the library and exercises policy recovery without GPU work. The second runs the CUDA test. For a longer run, use `./check --gpu --rounds 334 --report native-stress.json`. Reports refuse to overwrite an existing file. Inspect the JSON locally before sharing it. No data is uploaded. Keep WSL2 reports separate from native Linux results.

If the offline check fails, verify the checksum and extraction location. If the GPU test fails, check `nvidia-smi`, the driver, capacity, CUDA VMM support and additional preload settings. Remove the extracted directory to uninstall. The wrapper sets LD_PRELOAD only in test children. Never export it system-wide.

## Build from source

With the pinned Lean version, Python, pip and a C compiler, run `./check.sh`, build the [shared desktop](alpha.md) and run `./packaging/native.sh`. The latter downloads pinned CUDA headers, Zig and MinHook and builds the Linux kit plus the Windows native components. A local build with existing Zig and CUDA headers can instead run `bash experiment/build.sh` then `./packaging/linux.sh`.

## Native results

On 20 December 2026, Linux Mint 22.3 with kernel 7.0.0-44-generic, NVIDIA 595.112.07 and an RTX 4070 Laptop GPU reported 8,188 MiB total and 7,593 MiB free at startup. The host had 31,708 MiB RAM and no swap. The [arena test](../evidence/linux-4070.json) passed 1,004 switches with 1,002 verified 8 MiB checkpoints. The [PyTorch test](../evidence/linux-checkpoint-4070.json) used a separate process checkpoint mechanism. Both used the Lean executable built from `7b2c083`. The second report identifies the added test script and executable by SHA-256.

| Measurement | PyTorch 2.11.0+cu128 |
|---|---:|
| Simultaneous live workers | 2 |
| Synthetic FP16 weights per worker | 4,608 MiB |
| Restore count across three rounds | 6 |
| Weight bytes checked across restores | 27 GiB |
| Median checkpoint / restore | 1,324 ms / 751 ms |
| Free VRAM after every checkpoint | 7,593 MiB |
| Minimum VRAM released after a resumed turn | 4,925 MiB |

Each child creates 72 independent linear layers and records reference outputs. Lean gives the LLM class the first turn when both request service, followed by the image class. Those names identify priorities. Both workers use synthetic weights. The supervisor uses [NVIDIA's process checkpoint API](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__CHECKPOINT.html) on its own children. After each turn both can remain alive with their CUDA state parked in host memory.

On each resume the worker starts a CUDA counter update while parked. The controller waits 100 ms for unexpected progress, then restores and unlocks it. The worker checks its counter, original addresses, every weight byte against a regenerated reference, and the linear outputs. Weight signs alternate to detect stale restores. [Per-grant timings](../evidence/linux-checkpoint-4070.progress.jsonl) include the driver operations, state checks and policy acknowledgements. The restore interval ends before the full readback and inference checks finish. These numbers do not predict model serving latency.

A separate stop test left an incomplete report and released the workers. A request for 8,192 MiB was refused before launching either worker. An existing idle ComfyUI process stayed outside the test. This exercise uses scripted turns and known pause points. See the separate [real application checks](#native-image-and-video-results) for demand-driven switching. Recovery from driver failure remains unqualified.

## Optional PyTorch test

Use native Linux, one idle NVIDIA GPU, a CUDA-enabled PyTorch environment and a driver exposing the CUDA process checkpoint functions. Run the offline package check first. Run the following commands from the matching source checkout with its compiled Lean executable. The optional PyTorch fixture is a separate development benchmark. Use new report names. Start small and keep the machine on AC power.

```sh
python3 -B experiment/linux_checkpoint.py --mib 256 --rounds 2 --report small.json
python3 -B experiment/linux_checkpoint.py --mib 4608 --rounds 3 --duration-seconds 50 --report paired.json
python3 -B experiment/checkpoint_report.py paired.json
```

The larger test checks for 6,144 MiB free VRAM and 13,312 MiB available host RAM before **each** turn, including when both host snapshots exist. Allow extra RAM for the two snapshots, PyTorch and driver overhead. The test stops on a sampled GPU temperature of 80 °C or above, insufficient resources, a failed check or loss of AC at a turn boundary. Workers are disposable and discarded at exit. No system CUDA settings change.

For a timed stability run, keep the machine awake. This command spans 721 pairs of restores at two-minute intervals. It records one line per grant, including both startup grants. It takes slightly over 24 hours including startup and the last pair.

```sh
python3 -B experiment/linux_checkpoint.py --mib 4608 --rounds 721 --duration-seconds 86400 --report soak.json
python3 -B experiment/checkpoint_report.py soak.json
```

Create `soak.stop` next to the report to end the run early. Inspect `soak.progress.jsonl` during the run. Cancellation, suspension or a missed interval cannot satisfy the timed test. A completed report still requires review of RAM, file descriptors and latency over time. This fixture is separate from the real application and Windows release checks.
