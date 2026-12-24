"""Live opt-in check with two unregistered llama.cpp servers and local weights."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen
from urllib.error import URLError


def request(url, data=None):
    body = None if data is None else json.dumps(data).encode()
    req = Request(url, data=body, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=90) as r:
        return json.load(r)


def run(config, folder):
    env = dict(os.environ)
    if not config.inherited:
        env["LOCALAPPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"] = str(folder)
        env.pop("CUDA_INJECTION64_PATH", None)

    def ctl(*args):
        return json.loads(subprocess.check_output([config.controller, "auto", *args], env=env))["result"]

    if config.inherited:
        current = ctl("status")
        if not (current["this_install"] and current["live_swapping"]
                and env.get("CUDA_INJECTION64_PATH")) or current["apps"]:
            raise RuntimeError("Use the installed kit in a sharing session with no active clients")
        live = True
    else:
        enabled = ctl("enable", "--session")
        env["CUDA_INJECTION64_PATH"] = enabled["library"]
        driver = enabled.get("driver_dir")
        if driver:
            env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (driver, env.get("LD_LIBRARY_PATH"))))
        live = os.name == "nt" or bool(driver)
    servers = []
    outputs = {}

    def report():
        rows = ctl("status")["apps"]
        print([(r["name"], r["state"], r["turns"], r["tracked_mib"]) for r in rows], flush=True)
        return {r["pid"]: r for r in rows}

    try:
        for index in ((0, 1, 0, 1) if live else (0, 1)):
            if index == len(servers):
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    port = sock.getsockname()[1]
                url = f"http://127.0.0.1:{port}"
                log = folder / f"{index}.log"
                with log.open("wb") as stream:
                    p = subprocess.Popen([config.server, "-m", config.model, "--host", "127.0.0.1",
                                          "--port", str(port), "-c", "2048", "-ngl", "999", "-t", "3",
                                          "--parallel", "1", "--no-warmup"],
                                         stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, env=env)
                servers.append((p, url, log))
                if index == 1 and not live:
                    deadline = time.monotonic() + 20
                    while time.monotonic() < deadline:
                        rows = {r["pid"]: r for r in ctl("status")["apps"]}
                        if rows.get(p.pid, {}).get("state") == "waiting":
                            break
                        time.sleep(.1)
                    else:
                        raise RuntimeError("Linux server did not queue")
                    report()
                    servers[0][0].terminate()
                    servers[0][0].wait(timeout=15)
                deadline = time.monotonic() + 100
                while p.poll() is None and time.monotonic() < deadline:
                    try:
                        if request(url + "/health")["status"] == "ok":
                            break
                    except URLError:
                        time.sleep(.25)
                else:
                    raise RuntimeError(f"server failed to start ({p.poll()})")
            p, url, _ = servers[index]
            data = request(url + "/completion", {"prompt": "Count from one to ten. One, two,",
                           "temperature": 0, "seed": 17, "n_predict": 16, "cache_prompt": False})
            content = data["content"].encode()
            digest = hashlib.sha256(content).hexdigest()
            print("server", index, "tokens", data["tokens_predicted"], "content", digest[:12], flush=True)
            if not content or outputs.setdefault(index, digest) != digest:
                raise RuntimeError("output mismatch after switching")
            if p.pid not in report():
                raise RuntimeError("ordinary server did not join")
        if not live:
            assert outputs[0] == outputs[1] and len(report()) == 1
            print("PASS Linux exit handoff and matching replies")
            return
        assert outputs[0] == outputs[1]
        rows = report()
        counts = [rows[p.pid]["turns"] for p, _, _ in servers]
        resident = counts == [2, 1] and all(r["state"] == "active" for r in rows.values())
        if len(rows) != 2 or not (resident or min(counts) >= 2):
            raise RuntimeError("did not observe the first server resume and both servers return")
        print("PASS both original servers generated matching replies")
    except Exception:
        report()
        for _, _, log in servers:
            print(log.read_text(errors="replace")[-900:])
        raise
    finally:
        for p, _, _ in reversed(servers):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--inherited", action="store_true",
                        help="use the current login environment and only read automatic status")
    for flag in ("controller", "server", "model"):
        parser.add_argument("--" + flag, type=Path, required=True)
    with tempfile.TemporaryDirectory() as tmp:
        run(parser.parse_args(), Path(tmp))
