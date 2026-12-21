"""Long-lived, opt-in Windows session for local CUDA workers."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

PORTS = {"image": 8188, "llm": 18093, "basalt": 8090}
ROOT = Path(__file__).resolve().parents[1]
PACKAGED = (ROOT / "python/python.exe").is_file()
BASE = Path(os.environ.get("LOCALAPPDATA", Path.home()))
DATA = BASE / ("NVSwitchboard" if (BASE / "NVSwitchboard").exists() else "VRAMShift")
if PACKAGED:
    LOCAL = DATA
elif __package__:
    from .local_fixtures import LOCAL
else:
    from local_fixtures import LOCAL
LOGS = (DATA if PACKAGED else LOCAL) / "logs"
STATE = LOGS / "nvsb-session.json"


def listeners():
    import psutil
    return {name: c.pid for c in psutil.net_connections(kind="tcp4") if c.status == "LISTEN"
            for name, port in PORTS.items()
            if c.laddr.port == port and (name == "basalt" or c.laddr.ip in ("127.0.0.1", "0.0.0.0"))}


def owned(state, ports, parent):
    expected = state.get("ports", {})
    return ((bool(expected) or bool(state.get("instances"))) and set(expected) <= set(PORTS)
            and all(pid and ports.get(job) == pid and parent(pid) == state["broker"]
                    for job, pid in expected.items()))


def current(ports=None):
    import psutil
    ports = listeners() if ports is None else ports
    if STATE.exists():
        state = json.loads(STATE.read_bytes())
        try:
            if (owned(state, ports, lambda pid: psutil.Process(pid).ppid())
                    and psutil.Process(state["broker"]).create_time() == state["created"]
                    and all(psutil.Process(item["pid"]).ppid() == state["broker"]
                            and psutil.Process(item["pid"]).create_time() == item["created"]
                            for item in state.get("instances", {}).values())):
                return state
        except psutil.NoSuchProcess:
            pass
    if not ports:
        return None
    used = ", ".join(f"{name} port {PORTS[name]} PID {pid}" for name, pid in ports.items())
    raise RuntimeError(f"No verified VRAMShift session. Occupied: {used}. Existing servers left alone.")


def idle(queue, slots):
    return (not queue["queue_running"] and not queue["queue_pending"]
            and bool(slots) and all(slot["is_processing"] is False for slot in slots))


def preflight():
    if PACKAGED:
        for name in ("vramshift-policy.exe", "nvsb-apps.dll"):
            if not (ROOT / "build" / name).is_file():
                raise RuntimeError("Missing runtime component. Reinstall VRAMShift.")
        return None, str(ROOT / "build/vramshift-policy.exe"), DATA / "unused.key"
    share = ROOT.drive.split("\\")
    if len(share) != 4 or share[2].lower() not in ("wsl.localhost", "wsl$"):
        raise RuntimeError("Open the sibling VRAMShift checkout through the Windows WSL share")
    executable = ROOT / ".lake/build/bin/vramshift-policy"
    if not executable.is_file():
        raise RuntimeError("Build VRAMShift with ./check.sh in WSL first")
    key = Path(os.environ["VRAMSHIFT_GLIMMER_HOME"]) / "local.key"
    return share[3], "/" + executable.relative_to(ROOT.anchor).as_posix(), key


STARTS = {"start": ("llm", "image"), "start-llm": ("llm",), "start-image": ("image",),
          "start-16k": ("llm", "image"), "start-llm-16k": ("llm",)}


def context_for(action):
    return 16384 if action.endswith("-16k") else 131072


def mask(ports):
    return int("llm" in ports) + 2 * int("image" in ports)


def probe(details=False):
    ports = listeners()
    try:
        state = current(ports)
    except RuntimeError:
        # A standalone listener is never treated as a managed process.
        state = None
    if state:
        managed = mask(state["ports"])
        summary = managed, mask(ports) & ~managed, state.get("owner") or "none"
    else:
        summary = 0, mask(ports), "none"
    if not details:
        return summary
    # Older sessions always used the fixed 16K profile. Never infer the active
    # context from the setting for the next launch.
    context = state.get("context", 16384) if summary[0] & 1 else 0
    variant = standalone_glimmer(ports["llm"]) if summary[1] & 1 else "none"
    return *summary, context, basalt_status(), variant


def standalone_glimmer(pid):
    """Do not infer the model or adapter of an unmanaged process."""
    return "none"


def basalt_status():
    """Observe the installed local Basalt model without opening a LAN connection."""
    import http.client
    import psutil
    if not any(c.status == "LISTEN" and c.laddr.port == 8090 and
               c.laddr.ip in ("127.0.0.1", "0.0.0.0") for c in psutil.net_connections(kind="tcp4")):
        return "none"
    conn = http.client.HTTPConnection("127.0.0.1", 8090, timeout=1)
    try:
        conn.request("GET", "/health")
        data = json.loads(conn.getresponse().read(65536))
        if isinstance(data, dict) and data.get("loaded") and data.get("model") in ("deepseek", "unbound"):
            return data["model"]
        return "none" if isinstance(data, dict) and data.get("loaded") is False else "unknown"
    except (OSError, ValueError, http.client.HTTPException):
        return "unknown"
    finally:
        conn.close()


def publish(state, broker):
    state["owner"] = broker.owner
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    for n in range(10):
        try:
            tmp.replace(STATE)
            return
        except PermissionError:
            if n == 9:
                raise
            time.sleep(.02)


def can_close(workers, broker):
    if PACKAGED:
        from live import run
    else:
        from inference import run
    for job, client in list(workers.items()):
        if getattr(client, "integration", None) == "cuda":
            workers = {k: v for k, v in workers.items() if k != job}
        elif getattr(client, "integration", None) == "basalt":
            status = run(broker, client.api, "/status")
            if status.get("busy") is not False or status.get("queued") != 0:
                return False
            workers = {k: v for k, v in workers.items() if k != job}
        elif hasattr(type(client), "idle"):
            if not run(broker, client.idle):
                return False
            workers = {k: v for k, v in workers.items() if k != job}
    if "basalt" in workers:
        status = run(broker, workers["basalt"].api, "/status")
        if status.get("busy") is not False or status.get("queued") != 0:
            return False
    status, slots = (run(broker, workers["llm"].http, "/slots") if "llm" in workers
                     else (200, [{"is_processing": False}]))
    queue = (run(broker, workers["image"].api, "/queue") if "image" in workers
             else {"queue_running": [], "queue_pending": []})
    return status == 200 and idle(queue, slots)


@contextmanager
def lock(name, timeout):
    import msvcrt
    LOGS.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with (LOGS / name).open("a+b") as handle:
        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Another VRAMShift operation is still starting") from None
                time.sleep(.2)
        yield


def launch(action):
    preflight()
    log = LOGS / "nvsb.log"
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONPATH=str(LOCAL / ".venv/Lib/site-packages"))
    if PACKAGED:
        env.pop("PYTHONPATH", None)
    with log.open("ab") as out:
        child = subprocess.Popen([sys._base_executable, "-B", "-u", __file__, "serve", action],
                                 stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(720):
        if child.poll() is not None:
            failure = LOGS / f"failure-{child.pid}"
            if failure.is_file():
                message = failure.read_text()
                failure.unlink(missing_ok=True)
                raise RuntimeError(message)
            raise RuntimeError(f"Startup failed. See {log}")
        if STATE.is_file() and json.loads(STATE.read_bytes()).get("broker") == child.pid:
            return current()
        time.sleep(.5)
    raise RuntimeError(f"Startup still unconfirmed. Check {log} before retrying")


def extend(state, job, context):
    import psutil
    if job in listeners():
        raise RuntimeError(f"Port {PORTS[job]} is in use outside the managed session")
    token = uuid.UUID(state["session"]).hex
    if job == "llm" and "context" not in state and context != 16384:
        raise RuntimeError("The active older broker supports 16K only. Stop it when idle to use 131K.")
    choice = "llm-16k" if job == "llm" and context == 16384 and "context" in state else job
    request = LOGS / f"add-{choice}-{token}"
    request.touch(exist_ok=False)
    try:
        for _ in range(720):
            if not psutil.pid_exists(state["broker"]):
                raise RuntimeError(f"Broker exited during startup. Check {LOGS / 'nvsb.log'}")
            if STATE.is_file():
                updated = json.loads(STATE.read_bytes())
                if updated["session"] != token:
                    raise RuntimeError("Session changed during startup")
                if job in updated["ports"]:
                    return current()
            time.sleep(.5)
        raise RuntimeError(f"Check {LOGS / 'nvsb.log'} before retrying")
    finally:
        request.unlink(missing_ok=True)


def shutdown(state):
    import psutil
    request = LOGS / ("stop-" + uuid.UUID(state["session"]).hex)
    request.touch(exist_ok=False)
    try:
        parent = psutil.Process(state["broker"])
        parent.wait(timeout=30)
    except psutil.TimeoutExpired:
        raise RuntimeError("Session still running. Check both queues and the broker log.") from None
    except psutil.NoSuchProcess:
        pass
    finally:
        request.unlink(missing_ok=True)


def main(action):
    if PACKAGED and action not in ("catalog", "diagnostics", "rows") and not action.startswith(
            ("open-", "close-", "direct-", "terminate-")):
        raise ValueError("Use a configured application in the desktop launcher")
    if action == "catalog":
        from recipes import defaults
        print(json.dumps([] if PACKAGED else defaults()))
        return
    if action == "diagnostics":
        from diagnostics import export
        print(export(DATA))
        return
    if action.startswith(("direct-", "terminate-")):
        standalone(action)
        return
    if action == "rows":
        print(json.dumps(rows()))
        return
    if action.startswith(("open-", "close-")):
        row_action(action)
        return
    if action == "tray-status":
        print(*probe(details=True))
        return
    if action == "probe":
        print(*probe())
        return
    if action == "preflight":
        from inference import check_files
        if not PACKAGED:
            check_files(trial=False)
        from live import policy_process
        distro, lean, _ = preflight()
        with ExitStack() as stack:
            policy_process(stack, lean, distro)
        print(f"Found pinned runtime and verified Lean priority response at {distro} {lean}")
        return
    state = current()
    if action == "stop":
        if state and set(state.get("instances", {})) - {"llm", "image"}:
            for service in ("image", "llm"):
                instance = state["instances"].get(service)
                if instance:
                    request_row(state, f"close-{instance['row']}-{instance['token']}")
        elif state:
            shutdown(state)
        print("VRAMShift session closed")
        return
    if action in STARTS:
        if not state:
            state = launch(action)
        for job in STARTS[action]:
            if job not in state["ports"]:
                state = extend(state, job, context_for(action))
    elif action != "check":
        raise ValueError("Unknown controller action")
    if not state or (action == "check" and "image" not in state["ports"]):
        raise RuntimeError("No managed ComfyUI. Use desktop.py start or start ComfyUI from the tray")
    print(f"VRAMShift {state['broker']} | managed PIDs {state['ports']}")


def cli_row(job):
    # The separate desktop script uses pinned endpoints. Match by integration
    # and endpoint only. Never reserve an app ID or restore a deleted preset.
    if "LOCALAPPDATA" in os.environ:
        from recipes import entries, port_of
        for item in entries():
            if (item.get("Adapter") == {"llm": "llama", "image": "comfy"}.get(job)
                    and port_of(item) == PORTS[job] and "--lora-init-without-apply" not in item["Arguments"]):
                return item["Id"]
    return "cli_" + job


def rows():
    ports = listeners()
    try:
        state = current(ports)
    except RuntimeError:
        state = None
    state = state or {}
    instances = dict(state.get("instances", {}))
    for job, pid in state.get("ports", {}).items():
        if job not in instances:
            instances[job] = dict(row=cli_row(job), pid=pid, token="")
    def key(job):
        if job in PORTS:
            return f"port{PORTS[job]}"
        return instances.get(job, {}).get("row", job) if job and job.startswith("row_") else job
    external = {key(name) for name in ports if name not in instances}
    from recipes import entries, port_of
    import psutil
    requested = {port_of(item) for item in entries()}
    external.update(f"port{c.laddr.port}" for c in psutil.net_connections(kind="tcp4")
                    if c.status == "LISTEN" and c.laddr.port in requested)
    mapped = {key(job): value for job, value in instances.items()}
    for instance in direct_instances().values():
        mapped.setdefault(instance["binding"], instance)
    device = {}
    if os.name == "nt":
        try:
            from desktop import measure
            m = measure()
            device = dict(total=m.total, free=m.free, ram=m.available)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    history = [dict(t, row=instances[t["job"]]["row"]) for t in state.get("transfers", [])
               if t["job"] in instances]
    return dict(device=device, transfers=history, instances=mapped, outside=sorted(external - set(mapped)), owner=key(state.get("owner")),
                context=state.get("context", 16384) if "llm" in instances else 0, legacy=bool(state and "instances" not in state))


def job_for(preset):
    from recipes import binding, port_of
    port = port_of(preset)
    if not port:
        return "row_" + preset["Id"]
    if PACKAGED:
        return binding(preset)
    for key, adapter in (("llm", "llama"), ("image", "comfy"), ("basalt", "basalt")):
        if PORTS[key] == port and preset.get("Adapter") == adapter:
            return key
    return binding(preset)


def check_request(action, instances):
    import re
    from recipes import lookup
    match = re.fullmatch(r"(open)-([a-z0-9_]{1,64})|(close)-([a-z0-9_]{1,64})-([a-f0-9]{32})", action)
    if not match:
        raise ValueError("Invalid row command")
    row, token = match[2] or match[4], match[5]
    if token:
        for job, instance in instances.items():
            if instance["row"] == row and instance["token"] == token:
                return job, row, token
        raise RuntimeError("The selected instance changed. Refresh and try again.")
    from recipes import binding
    entry = lookup(row)
    job = job_for(entry)
    if job in instances or any(item["row"] == row or item.get("binding") == binding(entry)
                               for item in instances.values()):
        raise RuntimeError("Another app is using this endpoint. Stop that row first.")
    return job, row, None


def direct_instances():
    import psutil
    result = {}
    for file in LOGS.glob("direct-*.json"):
        try:
            item = json.loads(file.read_bytes())
            process = psutil.Process(item["pid"])
            if process.create_time() == item["created"]:
                result[item["row"]] = item
        except (psutil.NoSuchProcess, ValueError, KeyError, OSError):
            continue
    return result


def standalone(action):
    import psutil
    import re
    from recipes import binding, custom_command, environment, resolve
    match = re.fullmatch(r"direct-([a-z0-9_]{1,64})|terminate-([a-z0-9_]{1,64})-([a-f0-9]{32})", action)
    if not match:
        raise ValueError("Invalid standalone action")
    row = match[1] or match[2]
    record = LOGS / ("direct-" + row + ".json")
    if match[3]:
        item = direct_instances().get(row)
        if not item or item["token"] != match[3]:
            raise RuntimeError("The selected process changed.")
        process = psutil.Process(item["pid"])
        if process.create_time() != item["created"]:
            raise RuntimeError("PID was reused.")
        process.terminate()
        process.wait(10)
        record.unlink(missing_ok=True)
        return
    preset = resolve(row)
    if preset.get("Standalone") != "true" or preset["Adapter"] == "basalt":
        raise ValueError("Standalone launch requires an explicit setting and a direct executable.")
    state = rows()
    if (binding(preset) in state["outside"] or binding(preset) in state["instances"]
            or any(item["row"] == row for item in state["instances"].values())):
        raise RuntimeError("The app or endpoint is in use.")
    env = dict(os.environ)
    for name in list(env):
        if name.upper().startswith(("CUDA_INJECTION", "NVSB_", "PYTHONPATH")):
            env.pop(name)
    env.update(environment(preset))
    # Never let a long-lived child inherit the short-lived tray request's
    # stdout/stderr pipes. Otherwise ReadToEnd waits for the app to exit.
    with (LOGS / ("direct-" + row + ".log")).open("ab") as log:
        child = subprocess.Popen(custom_command(preset), executable=preset["File"], cwd=preset["Folder"],
                                 env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
    item = dict(pid=child.pid, created=psutil.Process(child.pid).create_time(), token=uuid.uuid4().hex,
                row=row, binding=binding(preset), gpu="Standalone", adapter="standalone")
    temp = record.with_suffix(".tmp")
    temp.write_text(json.dumps(item))
    temp.replace(record)


def row_action(action):
    try:
        state = current()
    except RuntimeError:
        if action.startswith("close-"):
            raise
        state = None
    if state and "instances" not in state:
        raise RuntimeError("The older controller cannot stop individual apps.")
    _, row, token = check_request(action, (state or {}).get("instances", {}))
    if not token:
        from recipes import lookup, binding
        preset = lookup(row)
        if preset.get("Standalone") == "true" or any(
                i["row"] == row or i["binding"] == binding(preset) for i in direct_instances().values()):
            raise RuntimeError("Launch mode changed or app is already open.")
    if state:
        request_row(state, action)
    else:
        launch(action)


def request_row(state, action):
    import psutil
    session = uuid.UUID(state["session"]).hex
    path = LOGS / ("row-" + session)
    nonce = uuid.uuid4().hex
    reply = LOGS / ("reply-" + nonce)
    temp = LOGS / ("request-" + nonce)
    temp.write_text(json.dumps(dict(action=action, nonce=nonce, expires=time.time() + 360)))
    temp.replace(path)
    try:
        for _ in range(1800):
            if reply.is_file():
                result = json.loads(reply.read_bytes())
                if result["error"]:
                    raise RuntimeError(result["error"])
                if result["last"]:
                    try:
                        psutil.Process(state["broker"]).wait(10)
                    except psutil.NoSuchProcess:
                        pass
                return
            if not psutil.pid_exists(state["broker"]) and not reply.exists():
                raise RuntimeError("Controller exited. See nvsb.log.")
            time.sleep(.2)
        raise RuntimeError("Still waiting for the controller. Check the row before retrying.")
    finally:
        path.unlink(missing_ok=True)
        reply.unlink(missing_ok=True)


def release(job, stacks, workers, broker):
    # The stack owns just this launch, including its process and pipe handles.
    client = workers.get(job) or broker.clients.get(job)
    stacks.pop(job).close()
    if client is not None and broker.clients.get(job) is client:
        broker.unregister(job, client)
    workers.pop(job, None)
    broker.classes.pop(job, None)
    if getattr(broker, "budget", None):
        broker.budget.rows.pop(job, None)


def start_worker(job, row, context, stacks, broker, key, workers, preset=None):
    if PACKAGED:
        from live import run
    else:
        from inference import Comfy, Muse, check_files, run
    from residency import require
    require(job not in workers, "Already running")
    if job in PORTS:
        require(job not in listeners(), f"Port {PORTS[job]} already in use")
    if preset is None:
        check_files(trial=False, job=job)
    else:
        from recipes import port_of
        port = port_of(preset)
        if port:
            from server_client import listener
            require(not listener(port), f"Port {port} already in use")
    rank = preset["Rank"] if preset else (2 if job == "image" else 3)
    broker.classes[job] = {3: "llm", 2: "image", 1: "video"}[rank]
    stack = stacks[job] = ExitStack()
    try:
        if broker.budget and preset is not None:
            from recipes import pin_limit
            from desktop import reserve_when_ready
            reserve_when_ready(broker, job, int(preset.get("BudgetMiB", 0)), pin_limit(preset))
        elif broker.budget:
            broker.reserve(job, 20480, 0)
        if preset is not None:
            from recipes import start_configured
            client = start_configured(stack, broker, job, preset, LOGS)
            client.integration = preset["Adapter"]
            if preset["Adapter"] != "cuda":
                run(broker, client.ready, timeout=320)
        elif job == "llm":
            client = Muse(stack, broker, port=PORTS[job], api_key=key.read_text().strip(),
                          log_dir=LOGS, context=context)
            run(broker, client.ready)
        else:
            client = Comfy(stack, broker, port=PORTS[job], log_dir=LOGS)
            require(run(broker, client.ready) == "cuda", "Expected CUDA ComfyUI")
        broker.wait(lambda: job in broker.ready, timeout=30)
        lazy = preset["Adapter"] == "comfy" if preset else job == "image"
        if not lazy:
            # A loaded tool alone does not prove that allocations participate.
            def allocated():
                return ((broker.owner == job and broker.command("status", "status").blocks > 0)
                        or broker.snapshots.get(job, (0,))[0] > 0)
            broker.wait(allocated, timeout=30)
        if job in PORTS:
            require(listeners().get(job) == client.proc.pid, f"Could not verify {job} listener")
        elif preset and port:
            require(listener(port) == client.proc.pid, f"Could not verify listener on {port}")
        workers[job] = client
        print(f"Managed {row} ready, PID {client.proc.pid}", flush=True)
        return client
    except Exception as exc:
        release(job, stacks, workers, broker)
        if isinstance(exc, TimeoutError):
            raise RuntimeError(f"{row} did not finish CUDA startup. Check the executable and {LOGS}.") from exc
        raise


def serve(initial):
    import psutil
    if PACKAGED and initial in STARTS:
        raise ValueError("Choose a configured application")
    if not PACKAGED:
        from inference import gpu_check
    from live import policy_process
    from residency import Broker, WorkerExit, require
    with lock("nvsb.lock", 0), ExitStack() as stack:
        # Per-app starts only require their own endpoint to be free.
        # The exclusive lifetime lock prevents a second broker.
        if initial in STARTS:
            require(current() is None, "Already running")
        distro, lean, key = preflight()
        if not PACKAGED and initial in STARTS:
            gpu_check()
        if PACKAGED:
            from controller import Controller
            policy = Controller(stack, lean, distro)
        else:
            policy = policy_process(stack, lean, distro)
        broker = Broker(policy, inference=True, desktop=initial not in STARTS)
        broker.parallel_save = PACKAGED and initial not in STARTS
        workers, stacks, instances = {}, {}, {}
        state = dict(broker=os.getpid(), created=psutil.Process().create_time(),
                     session=uuid.uuid4().hex, instances=instances)

        def cleanup():
            for child in list(stacks.values()):
                child.close()
        stack.callback(cleanup)

        def update():
            state["context"] = getattr(workers.get("llm"), "context", 0)
            state["ports"] = {j: c.proc.pid for j, c in workers.items() if j in PORTS}
            if broker.budget and instances:
                for name, info in instances.items():
                    if name not in broker.budget.rows:
                        continue
                    report = broker.reports.get(name)
                    gpu = (broker.phase if broker.owner == name else
                           "Memory pressure" if name in broker.backoff else
                           "Waiting" if name in broker.pending else
                           "Parked" if name in broker.snapshots else "Idle")
                    info.update(tracked=(report.tracked >> 20) if report else 0,
                                pinned=(report.pinned >> 20) if report else 0,
                                retained=((report.tracked-report.charge) >> 20) if report and report.tracked else 0,
                                snapshot=(broker.snapshots[name][1] >> 20) if name in broker.snapshots and broker.owner != name else 0,
                                gpu=gpu, budget=broker.budget.rows[name].cap,
                                mib=(report.saved_bytes >> 20) if report else 0,
                                age=int(time.monotonic() - broker.waiting.get(name, time.monotonic())))
                state["controller"] = broker.policy.process.pid
                state["transfers"] = broker.transfers
                state["telemetry"] = dict(epoch=broker.epoch, retries=broker.retries,
                    restored=broker.compared, restarts=broker.policy.restarts,
                    max_wait_ms=int(1000 * broker.max_wait))
            publish(state, broker)

        def include(job, row, context, preset=None):
            child = start_worker(job, row, context, stacks, broker, key, workers, preset)
            if preset:
                from recipes import binding
            instances[job] = dict(row=row, token=uuid.uuid4().hex, pid=child.proc.pid,
                                  binding=binding(preset) if preset else f"port{PORTS[job]}",
                                  adapter=preset["Adapter"] if preset else None,
                                  url=preset.get("Url", "") if preset else None,
                                  copy=str(preset.get("CopyUrl", "")).lower() == "true" if preset else False,
                                  created=psutil.Process(child.proc.pid).create_time(),
                                  rank=preset["Rank"] if preset else (2 if job == "image" else 3))

        def end(job):
            release(job, stacks, workers, broker)
            del instances[job]

        def act(action):
            job, row, token = check_request(action, instances)
            if token:
                if not can_close({job: workers[job]}, broker):
                    raise RuntimeError("This app is busy. Retry when its work finishes.")
                end(job)
            else:
                from recipes import resolve
                preset = resolve(row)
                require(job == job_for(preset), "Configuration changed during launch")
                include(job, row, 0, preset)

        if initial in STARTS:
            for job in STARTS[initial]:
                include(job, cli_row(job), context_for(initial))
        else:
            act(initial)
        update()
        if initial not in STARTS:
            broker.changed = update
        published = time.monotonic()
        stack.callback(STATE.unlink, missing_ok=True)
        stop = LOGS / ("stop-" + state["session"])
        request = LOGS / ("row-" + state["session"])
        additions = {choice: LOGS / ("add-" + choice + "-" + state["session"])
                     for choice in ("llm", "llm-16k", "image")}
        while workers:
            try:
                broker.pump(.05)
                if broker.budget and broker.owner and not broker.pending and time.monotonic() - published >= 2:
                    # Lazy workers can load gigabytes after their first grant.
                    # Poll only between transactions on the supervisor thread.
                    status = broker.command("status", "status")
                    if status.kind == "blocked" and broker.phase != "Unsupported CUDA path":
                        broker.stage("Unsupported CUDA path")
            except WorkerExit as exc:
                print(f"App exited: {exc}", flush=True)
                end(exc.job)
                if workers:
                    update()
                continue
            if state["owner"] != broker.owner or time.monotonic() - published >= 2:
                update()
                published = time.monotonic()
            if request.exists():
                try:
                    data = json.loads(request.read_bytes())
                    nonce = uuid.UUID(data["nonce"]).hex
                except (KeyError, ValueError, TypeError, AttributeError):
                    print("Ignored malformed request", flush=True)
                    continue
                finally:
                    request.unlink(missing_ok=True)
                error = ""
                try:
                    require(time.time() < data["expires"], "Expired request")
                    act(data["action"])
                except Exception as exc:
                    if isinstance(exc, WorkerExit) and exc.job in workers:
                        end(exc.job)
                    error = str(exc)
                    print(f"Row action failed: {error}", flush=True)
                if workers:
                    update()
                tmp = LOGS / ("response-" + nonce)
                tmp.write_text(json.dumps(dict(error=error, last=not workers)))
                tmp.replace(LOGS / ("reply-" + nonce))
                continue
            for choice, addition in additions.items():
                if not PACKAGED and addition.exists():
                    addition.unlink(missing_ok=True)
                    job = choice.split("-")[0]
                    if job not in workers and job not in listeners():
                        include(job, cli_row(job), context_for(choice))
                        update()
            if stop.exists():
                try:
                    if can_close(workers, broker) and stop.exists():
                        stop.unlink(missing_ok=True)
                        break
                except Exception as exc:
                    print(f"Cannot confirm idle state: {exc}", flush=True)
                stop.unlink(missing_ok=True)
                print("Stop refused. Retry when workers are idle.", flush=True)

if __name__ == "__main__":
    try:
        action = sys.argv[1]
        if action == "serve":
            try:
                serve(sys.argv[2])
            except Exception as exc:
                (LOGS / f"failure-{os.getpid()}").write_text(str(exc))
                raise
        elif action in STARTS or action == "stop" or action.startswith(("open-", "close-", "direct-", "terminate-")):
            # Serialize first connection only. A second click joins the live
            # session as soon as it exists, without waiting for a client exit.
            with lock("nvsb-control.lock", 370):
                main(action)
        else:
            main(action)
    except (RuntimeError, OSError, ValueError) as exc:
        sys.exit(str(exc))
