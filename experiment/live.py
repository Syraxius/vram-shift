"""Windows qualification harness. Only fresh child processes are controlled."""
import argparse
import contextlib
import ctypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time

from residency import Broker, LIMIT, require

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
MODEL = BUILD / "nvsb-micro.gguf"
SHA = "2eda49203f2f044f3dddf29a7dd7cc861ef5a0340f518a19613d73ba6d9c06b6"
if Path(__file__).with_name("local_fixtures.py").is_file():
    if __package__:
        from .local_fixtures import RUNTIME, SERVER, TORCH
    else:
        from local_fixtures import RUNTIME, SERVER, TORCH


def preflight(timeout=30):
    end = time.monotonic() + timeout
    while True:
        row = subprocess.check_output(["nvidia-smi", "-i", "0", "--query-gpu=memory.free,utilization.gpu",
                                       "--format=csv,noheader,nounits"], text=True)
        free, usage = map(int, row.strip().split(","))
        if free >= 1500 and usage <= 20:
            print(f"  preflight {free} MiB free, {usage}% busy", flush=True)
            return
        require(time.monotonic() < end, "GPU headroom unavailable")
        time.sleep(1)


def pipe_pair():
    import msvcrt
    read, write = os.pipe()
    return os.fdopen(read, "rb", 0), os.fdopen(write, "wb", 0), [
        msvcrt.get_osfhandle(read), msvcrt.get_osfhandle(write)]


class Agent:
    def __init__(self, stack, job, args, broker, *, inference_cwd=None, api_key=None, log_dir=None,
                 target=None, extra_env=None, forward=False):
        self.job = job
        env = os.environ.copy()
        env.pop("NVSB_PINNED_MIB", None)
        env.pop("NVSB_CAP_MIB", None)
        for key in ("NVSB_LAB_PRESSURE", "NVSB_READ", "NVSB_WRITE", "NVSB_TEST", "CUDA_INJECTION64_PATH"):
            require(key not in env, f"unexpected inherited CUDA test setting {key}")
        if target:
            env.pop("PYTHONPATH", None)
            env.pop("PYTHONNOUSERSITE", None)
            env.update(extra_env or {})
        std = subprocess.PIPE if job == "image" and not inference_cwd else subprocess.DEVNULL
        label = "inference" if inference_cwd else "live"
        tool = "nvsb-inference.dll" if inference_cwd else "nvsb-live.dll"
        if target:
            tool = "nvsb-apps.dll"
        elif inference_cwd:
            env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
            if job == "image":
                # Run the venv's base interpreter directly so the inherited handles
                # and process lifetime belong to the actual CUDA process.
                env.update(PYTHONNOUSERSITE="1", PYTHONPATH=str(Path(inference_cwd).parent /
                                                                ".venv/Lib/site-packages"))
        log = stack.enter_context(((log_dir or BUILD) /
            f"{label}-{job}-{'managed' if broker else 'base'}.log").open("ab" if log_dir else "wb"))
        if job == "llm" and not target:
            self.key = api_key if api_key is not None else secrets.token_hex(24)
            require(self.key, "empty Glimmer key")
            env["LLAMA_API_KEY"] = self.key
            env["PATH"] = str(RUNTIME / "cuda13") + os.pathsep + env["PATH"]
            env.pop("GGML_CUDA_DISABLE_GRAPHS", None)
        elif not target:
            env["PYTORCH_CUDA_ALLOC_CONF"] = "backend:native"
        options = subprocess.STARTUPINFO()
        with contextlib.ExitStack() as temporary:
            if broker:
                if getattr(broker, "budget", None):
                    reservation = broker.budget.rows[job]
                    env.update(NVSB_CAP_MIB=str(reservation.cap), NVSB_PINNED_MIB=str(reservation.pins))
                if broker.test_pressure:
                    env["NVSB_LAB_PRESSURE"] = "1"
                if getattr(broker, "parallel_save", False):
                    env["NVSB_LAB_SAVE"] = "1"
                if getattr(broker, "partial", False):
                    env.update(NVSB_LAB_DELTA="1", NVSB_LAB_SAVE="1")
                child_read, self.writer, ids_in = pipe_pair()
                self.reader, child_write, ids_out = pipe_pair()
                temporary.enter_context(child_read)
                temporary.enter_context(child_write)
                stack.enter_context(self.writer)
                stack.enter_context(self.reader)
                handles = [ids_in[0], ids_out[1]]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                options.lpAttributeList = {"handle_list": handles}
                if target:
                    require((BUILD / tool).is_file() and Path(target).is_file(), "Missing CUDA runtime or app")
                    env["NVSB_REPORT_V2"] = "1"
                    env["NVSB_APP_TARGET"] = str(Path(target).resolve())
                env["NVSB_TOOL" if forward else "CUDA_INJECTION64_PATH"] = str(BUILD / tool)
                env.update(NVSB_READ=str(handles[0]), NVSB_WRITE=str(handles[1]))
            command = args if isinstance(args, str) else [str(a) for a in args]
            self.proc = subprocess.Popen(command, executable=target if target and not forward else None,
                                         cwd=inference_cwd or BUILD, env=env, stdin=std,
                                         stdout=log if job == "llm" or inference_cwd else std, stderr=log,
                                         startupinfo=options, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
        stack.callback(self.close)
        if broker:
            broker.register(job, self)

    def close(self):
        # Only children spawned in this test, never an installed or running service.
        if self.proc.poll() is None:
            self.proc.terminate()
        self.proc.wait(timeout=10)
        for f in (self.proc.stdout, self.proc.stdin):
            if f:
                f.close()

    def alive(self):
        require(self.proc.poll() is None, f"{self.job} child exited {self.proc.returncode}, see build/live-*.log")


class Llama(Agent):
    def __init__(self, stack, broker):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        super().__init__(stack, "llm", [
            SERVER, "-m", MODEL.name, "--host", "127.0.0.1", "--port", str(self.port),
            "-ngl", "99", "--fit", "off", "-c", "128", "-b", "64", "-ub", "64", "-np", "1", "-t", "2",
            "--no-ui", "--no-warmup"], broker)

    def http(self, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=45)
        try:
            conn.request("GET" if data is None else "POST", path,
                         None if data is None else json.dumps(data), {"Content-Type": "application/json",
                            "Authorization": "Bearer " + self.key})
            reply = conn.getresponse()
            return reply.status, json.loads(reply.read())
        finally:
            conn.close()

    def ready(self):
        for _ in range(300):
            self.alive()
            try:
                if self.http("/health")[0] == 200:
                    return True
            except (ConnectionError, TimeoutError):
                pass
            time.sleep(.1)
        raise TimeoutError("model did not load")

    def infer(self, prompt):
        self.alive()
        status, data = self.http("/completion", dict(prompt=prompt, n_predict=24, temperature=0,
                                                    seed=113, cache_prompt=True, return_tokens=True))
        require(status == 200 and data.get("tokens_predicted", 0) > 0, f"completion status {status}")
        require(len(data.get("tokens", [])) == data["tokens_predicted"], "missing token IDs")
        return data["content"], data["tokens"], data["tokens_predicted"]


class Torch(Agent):
    def __init__(self, stack, broker):
        super().__init__(stack, "image", [TORCH, "-B", ROOT / "experiment/live_client.py"], broker)

    def infer(self, n):
        self.alive()
        self.proc.stdin.write(f"{n}\n".encode())
        self.proc.stdin.flush()
        raw = self.proc.stdout.readline()
        require(raw, "PyTorch returned no result, see build/live-image-*.log")
        return json.loads(raw)


def task(fn, *args):
    result = queue.Queue()

    def invoke():
        try:
            result.put((True, fn(*args)))
        except Exception as exc:
            result.put((False, exc))
    threading.Thread(target=invoke, daemon=True).start()
    return result


def run(broker, fn, *args, timeout=260):
    result = task(fn, *args)
    if broker:
        broker.wait(lambda: not result.empty(), timeout=timeout)
    ok, value = result.get(timeout=timeout)
    if not ok:
        raise value
    return value


def finish(broker, result):
    if broker:
        broker.wait(lambda: not result.empty())
    success, value = result.get(timeout=90)
    if not success:
        raise value
    return value


def policy_process(stack, lean_path, distro):
    from desktop import Policy
    return Policy(stack, lean_path, distro)


P1 = "Once upon a time, there was a small bird"
P2 = P1 + " who lived beside a river"
COUNTS = [1, 128, 2048]


def baseline(which):
    preflight()
    with contextlib.ExitStack() as stack:
        if which == "llm":
            client = Llama(stack, None)
            client.ready()
            ref = [client.infer(prompt) for prompt in (P1, P2)]
            print("PASS direct llama.cpp baseline", [r[2] for r in ref], flush=True)
        else:
            client = Torch(stack, None)
            ref = [finish(None, task(client.infer, n))["digest"] for n in COUNTS]
            print("PASS direct PyTorch baseline", flush=True)
        return ref


def qualify(args):
    require(os.name == "nt", "run this harness with Windows Python")
    require(hashlib.sha256(MODEL.read_bytes()).hexdigest() == SHA, "model digest mismatch")
    require(SERVER.is_file() and TORCH.is_file(), "local test runtimes unavailable")
    llm_ref = baseline("llm")
    torch_ref = baseline("image")
    preflight()
    with contextlib.ExitStack() as stack:
        broker = Broker(policy_process(stack, args.lean, args.distro))
        broker.test_pressure = args.test_pressure
        if args.image_first:
            torch = Torch(stack, broker)
            initial = finish(broker, task(torch.infer, COUNTS[0]))
            require(broker.owner == "image" and initial["digest"] == torch_ref[0]
                    and initial["total"] == LIMIT, "image-first inference failed")
        llm = Llama(stack, broker)
        finish(broker, task(llm.ready))
        first = finish(broker, task(llm.infer, P1))
        require(first == llm_ref[0] and broker.owner == "llm", "llama baseline mismatch or bypass")
        print("PASS managed llama.cpp first completion", flush=True)
        if not args.image_first:
            torch = Torch(stack, broker)
        a = finish(broker, task(torch.infer, COUNTS[0]))
        require(broker.owner == "image" and a["digest"] == torch_ref[0] and a["total"] == LIMIT,
                "PyTorch baseline or budget mismatch")
        require(broker.snapshots["llm"][1] >= 10 << 20 and broker.last_park["llm"].queries > 0,
                "llama model or memory query was not captured")
        if args.image_first:
            require(initial == a, "PyTorch state changed on first handoff")
        image_view = broker.command("status", "status")
        require(a["free"] + image_view.charge == LIMIT, "incorrect private memory view")
        combined = broker.snapshots["llm"][2] + image_view.charge
        require(combined > LIMIT, "workloads fit in the same managed budget")
        print(f"PASS {combined >> 20} MiB combined backing in one {LIMIT >> 20} MiB slot", flush=True)
        require(llm.http("/health")[0] == 200, "parked endpoint unavailable")
        print("PASS PyTorch first inference and parked llama.cpp health", flush=True)
        for i in range(args.rounds):
            prompt = P2 if i % 2 == 0 else P1
            b = finish(broker, task(llm.infer, prompt))
            require(b == llm_ref[1 - i % 2] and broker.owner == "llm", "llama resume mismatch")
            c = finish(broker, task(torch.infer, COUNTS[1]))
            require(c["digest"] == torch_ref[1] and c["pointer"] == a["pointer"] and
                    (c["total"], c["free"]) == (a["total"], a["free"]), "PyTorch resume mismatch")
            require(broker.owner == "image", "PyTorch submission bypass")
            print(f"PASS inference pair {i+1} | tokens, tensors, pointers and budget", flush=True)
        # A real LLM request must displace a busy lower-class process without
        # either client explicitly yielding or knowing the broker exists.
        before = broker.command("status", "status")
        work = task(torch.infer, COUNTS[2])
        end = time.monotonic() + 5
        while True:
            active = broker.command("status", "status")
            if active.submissions >= before.submissions + 32:
                break
            require(time.monotonic() < end and work.empty(), "missing active GPU work")
        interrupt = task(llm.infer, P1)
        broker.wait(lambda: broker.owner == "llm")
        require(work.empty(), "lower-class work finished before preemption")
        require(finish(broker, interrupt) == llm_ref[0], "interrupted LLM mismatch")
        after = finish(broker, work)
        require(after["digest"] == torch_ref[2] and after["pointer"] == a["pointer"]
                and after["total"] == LIMIT and after["free"] == a["free"],
                "interrupted PyTorch work changed")
        require(broker.owner == "image" and broker.restores >= 2*args.rounds + 2, "missing restores")
        last = broker.command("status", "status")
        require(last.graphs >= args.rounds + 2, "no evidence of intercepted CUDA graph replay")
        print(f"PASS priority interruption, resume and {last.graphs} PyTorch graph launches", flush=True)
        if args.test_pressure:
            require(broker.retries >= 2, "expected partial restore retries from both clients")
        print(f"PASS {broker.restores} restores | {broker.compared} bytes compared", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lean", required=True)
    parser.add_argument("--distro", default="Ubuntu")
    parser.add_argument("--image-first", action="store_true")
    parser.add_argument("--test-pressure", action="store_true")
    parser.add_argument("--rounds", type=int, choices=range(1, 33), default=2)
    parameters = parser.parse_args()
    require(os.name == "nt", "use Windows Python")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel.CreateMutexW(None, False, r"Local\NVSwitchboard.SwapCheck.v1")
    require(bool(mutex) and ctypes.get_last_error() != 183, "another swap check is running")
    try:
        qualify(parameters)
    finally:
        kernel.CloseHandle(mutex)
