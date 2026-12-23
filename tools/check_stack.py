"""Test two existing local rows and one trusted ComfyUI API graph. Preview by default."""

import argparse
import asyncio
import hashlib
import http.client
import io
import json
import re
import subprocess
import sys
import time
import urllib.parse
import uuid
from pathlib import Path


class Refused(Exception):
    """Only fixed, non-sensitive descriptions are exposed to callers."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def select(state, llm, comfy, mode):
    by_id = {r["id"]: r for r in state["rows"]}
    require(llm != comfy and {llm, comfy} <= by_id.keys(), "Choose two distinct existing IDs.")
    a, b = by_id[llm], by_id[comfy]
    require((state.get("gpu_check") or {}).get("status") != "running", "Hardware check already running.")
    require(not any(r.get("instance_id") for r in state["rows"]), "Finish the current session first.")
    require(
        (state.get("lab") or {}).get("state") not in ("Running", "Waiting for GPU"), "Benchmark active."
    )
    require(a["adapter"] == "llama" and b["adapter"] == "comfy", "Expected llama.cpp and ComfyUI.")
    require(a["rank"] > b["rank"], "Give llama.cpp higher priority.")
    require(
        a["port"] != b["port"]
        and all(
            r["status"] == "Stopped" and 0 < r["port"] <= 65535
            and r["shared"] == (mode not in ("native", "concurrent"))
            for r in (a, b)
        ),
        "Check launch modes, ports and status.",
    )
    if mode == "pressure":
        require(state["platform"] == "Linux", "Use a Linux pressure trace.")
    if mode in ("interrupt", "pressure") and state["platform"] == "Linux":
        require(
            b.get("linux_preempt"), "Enable experimental Linux interruption on a disposable row first."
        )
    return a, b


def identities(state, started, revision):
    require(state["revision"] == revision, "Catalog changed during check.")
    live = {r["id"]: (r["instance_id"], r["pid"]) for r in state["rows"] if r.get("instance_id")}
    require(live == started, "One or more instances changed.")


def check_pair(state, llm, comfy, *, starting=False):
    """Allow an admitted Windows renderer to acquire its first lease on demand."""
    require((state.get("adaptive") or {}).get("mode") == "concurrent", "Pair not admitted.")
    owners = {r["id"] for r in state["rows"] if r.get("owner") is True}
    if owners == {llm, comfy}:
        return
    renderer = next((r for r in state["rows"] if r["id"] == comfy), {})
    require(
        starting and state["platform"] == "Windows" and owners == {llm}
        and renderer.get("owner") is False and renderer.get("status") == "Idle"
        and renderer.get("tracked_mib") == 0 and renderer.get("parked_mib") == 0,
        "Expected both workers to own the GPU.",
    )


def fresh_transfers(before, after):
    # The CLI exposes a sliding window. A surviving numbered suffix binds the
    # two observations even if earlier, unrelated activity was evicted.
    if not any("sequence" in e for e in before + after):
        require(after[: len(before)] == before, "Transfer history rolled over.")
        return after[len(before):]
    for events in (before, after):
        require(
            all(type(e.get("sequence")) is int and e["sequence"] > 0 for e in events)
            and all(y["sequence"] == x["sequence"] + 1 for x, y in zip(events, events[1:])),
            "Incomplete transfer sequence.",
        )
    if not before:
        require(not after or after[0]["sequence"] == 1, "Missing first transfer.")
        return after
    require(after, "Transfer history disappeared.")
    overlap = before[-1]["sequence"] - after[0]["sequence"] + 1
    require(
        0 < overlap <= min(len(before), len(after)) and before[-overlap:] == after[:overlap],
        "Transfer history lost its anchor.",
    )
    return after[overlap:]


def transfers(before, after, a, b, count):
    pairs = []
    for e in fresh_transfers(before, after):
        kind = e.get("action") or {"copied": "Saved", "restored": "Restored"}.get(e.get("kind"))
        if kind in ("Saved", "Restored") and e.get("logical_bytes", e.get("mib", 1)) > 0:
            pairs.append((e["row"], kind))
    turn = [(b, "Saved"), (a, "Restored"), (a, "Saved"), (b, "Restored")]
    # Windows can evict the warmed LLM on the renderer's first CUDA work,
    # after readiness. This initial save is separate from each round trip.
    if not before and pairs[:1] == [(a, "Saved")]:
        pairs = pairs[1:]
    require(
        pairs == (turn * count if count else turn[:2]), "Expected complete GPU round trips for this job."
    )
    return count


def pressure_trace(before, after, llm, comfy, state):
    """Require a real Linux pressure transition and a complete resume for every save pair."""
    require(state == {"mode": "exclusive", "low_samples": 2}, "Expected an exclusive pressure fallback.")
    events = fresh_transfers(before, after)
    pairs = [(e["row"], e["action"]) for e in events]
    require(pairs and pairs[0] in ((llm, "Saved"), (comfy, "Saved")), "Missing pressure release.")
    saved = pairs[0][0]
    other = comfy if saved == llm else llm
    for i, event in enumerate(pairs[1:]):
        expected = (other, "Saved") if i % 2 == 0 else (saved, "Restored")
        require(event == expected, "Incomplete pressure handoff.")
        if i % 2:
            saved, other = other, saved
    require(len(pairs) % 2 == 1 and other == comfy, "Renderer was not restored.")
    return sum(pair == (comfy, "Restored") for pair in pairs)


def linux_trace(before, after, llm, comfy, count):
    """Only the fresh CUDA operations for this job, with private row IDs removed."""
    transfers(before, after, llm, comfy, count)
    roles = {llm: "llm", comfy: "renderer"}
    fresh = fresh_transfers(before, after)
    require(
        len(fresh) == (4 * count if count else 2)
        and all(
            e.get("row") in roles
            and e.get("action") in ("Saved", "Restored")
            and type(e.get("ms")) is int
            and e["ms"] >= 0
            for e in fresh
        ),
        "Missing or ambiguous Linux checkpoint timings.",
    )
    managed = [e for e in fresh if e.get("managed_memory")]
    if managed:
        require(
            all((e.get("managed_memory") is True) == (e["row"] == llm) for e in fresh),
            "Inconsistent managed worker history.",
        )
    return [
        dict(role=roles[e["row"]], action=e["action"], ms=e["ms"],
             **({"managed_memory": True} if e.get("managed_memory") else {}))
        for e in fresh
    ]


def validate_graph(graph, node, steps):
    require(
        isinstance(graph, dict)
        and all(isinstance(v, dict) and "class_type" in v and "inputs" in v for v in graph.values()),
        "Use a trusted API-format workflow.",
    )
    require(
        any(n["class_type"] == "SaveImage" for n in graph.values()), "Save PNG frames with SaveImage."
    )
    sampler = graph.get(node, {})
    total = sampler.get("inputs", {}).get("steps")
    require(
        sampler.get("class_type") == "KSampler"
        and type(total) is int
        and 0 < len(steps) <= 5
        and steps == sorted(set(steps))
        and 0 < steps[0] <= steps[-1] < total,
        "Choose increasing interior KSampler steps.",
    )
    return total


def compare(reference, result):
    require(
        reference.get("passed") and reference["mode"] in ("sequential", "native"),
        "Use a successful uninterrupted control.",
    )
    require(reference.get("protocol") == result.get("protocol"), "Different test protocol.")
    if result.get("segments"):
        require(
            [s["graph_sha256"] for s in reference["segments"]]
            == [s["graph_sha256"] for s in result["segments"]],
            "Different checkpoints.",
        )
    for key in (
        "revision",
        "hardware",
        "graph_sha256",
        "node",
        "steps",
        "cache_prompt",
        "reply_sha256",
        "frame_sha256",
    ):
        require(reference[key] == result[key], "Control mismatch in " + key)
    result["matches_control"] = True


def connected(pid, port):
    import psutil

    return any(
        c.status == psutil.CONN_LISTEN and c.laddr.ip == "127.0.0.1" and c.laddr.port == port
        for c in psutil.Process(pid).net_connections(kind="tcp4")
    )


class Trial:
    def __init__(self, args, result):
        self.args, self.result = args, result
        self.started = {}
        self.active = False
        self.key = ""

    def ctl(self, *args):
        cmd = subprocess.run([self.args.ctl, *args], capture_output=True, timeout=930)
        require(cmd.returncode == 0, "Controller refused " + args[0] + ". Check local status.")
        return json.loads(cmd.stdout)["result"]

    def status(self):
        state = self.ctl("status")
        identities(state, self.started, self.revision)
        for row in state["rows"]:
            if row["id"] == self.args.llm and row.get("host_budget_mib"):
                self.result["llm_host_budget_mib"] = row["host_budget_mib"]
                self.result["llm_host_observed_bytes"] = max(
                    row.get("host_used_bytes") or 0, self.result.get("llm_host_observed_bytes", 0)
                )
        return state

    def plan(self):
        args = self.args
        state = self.ctl("status")
        self.revision = state["revision"]
        a, b = select(state, args.llm, args.comfy, args.mode)
        self.ports = {r["id"]: r["port"] for r in (a, b)}
        data = args.workflow.read_bytes()
        self.graph = json.loads(data)
        self.total = validate_graph(self.graph, args.node, args.steps)
        device = state["device"]
        self.free = device["free"]
        self.result.update(
            schema=1,
            cache_prompt=False,
            mode=args.mode,
            graph_sha256=sha(data),
            hardware=dict(
                platform=state["platform"],
                gpu=device["device"],
                driver=device["driver"],
                total_mib=device["total"],
            ),
            node=args.node,
            steps=args.steps,
            revision=json.loads((args.ctl.parent / "manifest.json").read_bytes())["revision"],
            gpu_check=(state.get("gpu_check") or {}).get("status"),
        )
        return state

    def request(self, row, path, body=None, binary=False, stream=False):
        pid = self.started[row][1]
        port = self.ports[row]
        require(connected(pid, port), "Expected a loopback listener owned by this instance.")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=180)
        headers = {"Content-Type": "application/json"}
        if row == self.args.llm and self.key:
            headers["Authorization"] = "Bearer " + self.key
        try:
            conn.request(
                "GET" if body is None else "POST",
                path,
                json.dumps(body).encode() if body is not None else None,
                headers,
            )
            reply = conn.getresponse()
            require(reply.status == 200, "Local endpoint did not return HTTP 200.")
            if stream:
                return collect_tokens(reply)
            raw = reply.read(64 << 20)
            require(len(raw) < 64 << 20, "Response too large.")
            return raw if binary else json.loads(raw or b"{}")
        finally:
            conn.close()

    def ask(self):
        return self.request(
            self.args.llm,
            "/completion",
            dict(
                prompt="The capital of France is",
                n_predict=8,
                temperature=0,
                seed=31,
                cache_prompt=False,
                stream=True,
            ),
            stream=True,
        )

    def start(self, row):
        self.status()
        started = self.ctl("start", row, "--revision", self.revision)
        self.started[row] = started["instance_id"], started["pid"]
        self.status()
        if self.args.mode in ("native", "concurrent"):
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if connected(started["pid"], self.ports[row]):
                    try:
                        self.request(row, "/health" if row == self.args.llm else "/queue")
                        return
                    except (Refused, ConnectionError):
                        pass
                time.sleep(0.5)
            raise Refused("Standalone service did not become ready.")

    def released(self):
        for _ in range(90):
            if self.status()["device"]["free"] >= self.free - 2048:
                return
            time.sleep(0.5)
        raise Refused("VRAM did not return. Check native sleep or unload settings.")

    def check_empty(self):
        queue = self.request(self.args.comfy, "/queue")
        require(queue["queue_running"] == [] and queue["queue_pending"] == [], "Another job is queued.")

    def frames(self, job):
        from PIL import Image

        entry = self.request(self.args.comfy, "/history/" + job)[job]
        require(
            entry["status"]["status_str"] == "success" and entry["status"]["completed"],
            "No successful history for this job.",
        )
        frames = []
        for node, out in sorted(entry["outputs"].items()):
            if self.graph.get(node, {}).get("class_type") != "SaveImage":
                continue
            for frame in out["images"]:
                require(frame["type"] == "output", "Expected saved outputs.")
                url = "/view?" + urllib.parse.urlencode(
                    {k: frame[k] for k in ("type", "subfolder", "filename")}
                )
                with Image.open(io.BytesIO(self.request(self.args.comfy, url, binary=True))) as im:
                    require(im.format == "PNG", "Expected PNG.")
                    frames.append(sha(str(im.size).encode() + im.convert("RGBA").tobytes()))
        require(frames, "No saved PNG frames.")
        return frames

    def run(self):
        # Check optional dependencies before launching either server.
        from importlib.util import find_spec

        require(
            all(find_spec(m) for m in ("aiohttp", "psutil", "PIL")),
            "Install aiohttp, psutil and Pillow.",
        )
        args = self.args
        if args.key_file:
            self.key = args.key_file.read_text().strip()
            require(self.key and not any(c.isspace() for c in self.key), "Invalid key file.")
        self.ctl("check")
        if self.result["gpu_check"] != "passed":
            require(self.ctl("check-gpu")["status"] == "passed", "Hardware check failed.")
            self.result["gpu_check"] = "passed"
        try:
            self.start(args.llm)
            _, _, reference = self.ask()
            if args.mode == "native":
                self.released()
            self.start(args.comfy)
            self.active = True
            self.check_empty()
            status = self.status()
            before = status["transfers"]
            if args.mode in ("adaptive", "pressure"):
                check_pair(status, args.llm, args.comfy, starting=args.mode == "adaptive")
            asyncio.run(self.probe(reference, before))
            self.status()
            self.result["same_instances"] = True
        finally:
            # Keep both workers for inspection if a submission, wait or reply
            # is ambiguous. Never issue a replacement prompt or a broad stop.
            if not self.active:
                for row in reversed(list(self.started)):
                    self.status()
                    self.ctl("stop", row, "--instance", self.started[row][0])
                    del self.started[row]
            self.result["cleanup_complete"] = not self.started

    def release_native(self, job):
        self.check_empty()
        self.request(self.args.comfy, "/free", dict(unload_models=True, free_memory=True))
        self.released()

    async def probe(self, reference, before):
        import aiohttp

        args = self.args
        row = args.comfy
        sid = uuid.uuid4().hex
        url = f"ws://127.0.0.1:{self.ports[row]}/ws?clientId={sid}"
        require(connected(self.started[row][1], self.ports[row]), "Renderer listener changed.")
        requests, tasks = [], []
        self.result["requests"] = requests
        pending = args.steps.copy()
        async with (
            aiohttp.ClientSession() as client,
            client.ws_connect(url, autoclose=True, heartbeat=None, autoping=False) as ws,
        ):
            require((await ws.receive_json(timeout=10))["data"]["sid"] == sid, "Wrong socket.")
            # Use the same high-resolution clock as the streamed reply. On
            # Windows, Python 3.12 monotonic() can tick only every 15.6 ms.
            start = time.perf_counter()
            self.active = True
            job = (
                await asyncio.to_thread(
                    self.request, row, "/prompt", dict(prompt=self.graph, client_id=sid)
                )
            )["prompt_id"]
            require(re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", job), "Invalid prompt ID.")
            self.result["prompt_id"] = job
            print(
                json.dumps(dict(event="submitted", prompt_id=job, instance_id=self.started[row][0])),
                file=sys.stderr,
                flush=True,
            )
            last = 0
            while True:
                remaining = start + args.timeout - time.perf_counter()
                require(remaining > 0, "Deadline reached. Inspect the original job.")
                message = await ws.receive(timeout=remaining)
                if message.type in (
                    aiohttp.WSMsgType.BINARY,
                    aiohttp.WSMsgType.PING,
                    aiohttp.WSMsgType.PONG,
                ):
                    continue
                event = message.json()
                data = event["data"]
                if data.get("prompt_id") != job:
                    continue
                kind = event["type"]
                require(
                    kind not in ("execution_error", "execution_interrupted"),
                    "Render failed or interrupted.",
                )
                if kind == "execution_success":
                    finish = time.perf_counter()
                    break
                if (
                    kind != "progress"
                    or str(data.get("node")) != args.node
                    or data.get("max") != self.total
                ):
                    continue
                step = data["value"]
                require(last < step <= self.total, "Nonmonotone sampler.")
                # ComfyUI may start entirely on CPU. Verify both leases on the
                # first live sampler event, before accepting a Windows overlap.
                if not last and args.mode == "adaptive" and self.result["hardware"]["platform"] == "Windows":
                    check_pair(await asyncio.to_thread(self.status), args.llm, row)
                    self.result["joint_owner_step"] = step
                last = step
                if pending and step >= pending[0]:
                    require(step == pending.pop(0), "Missed the requested step.")
                    requests.append(dict(step=step, sent_ms=ms(time.perf_counter() - start)))
                    if args.mode in ("interrupt", "concurrent", "adaptive", "pressure"):
                        tasks.append(asyncio.create_task(asyncio.to_thread(self.ask)))
        self.result["render_ms"] = ms(finish - start)
        require(not pending and last == self.total, "Missing progress or cached workflow.")
        if args.mode in ("interrupt", "concurrent", "adaptive", "pressure"):
            replies = await asyncio.gather(*tasks)

        else:
            if args.mode == "native":
                self.release_native(job)
            replies = [self.ask() for _ in requests]
        scheduled = args.mode not in ("native", "concurrent")
        recent = self.status()["transfers"] if scheduled else []
        self.check_empty()
        self.active = False
        if args.mode in ("adaptive", "pressure"):
            status = self.status()
            self.result["adaptive"] = status.get("adaptive")
            if args.mode == "adaptive" and (self.result["adaptive"] or {}).get("mode") == "concurrent":
                check_pair(status, args.llm, row)
                require(not fresh_transfers(before, recent), "Unexpected transfer during concurrent execution.")
                self.result["round_trips"] = 0
            else:
                require(status["platform"] == "Linux", "Unexpected Windows handoff.")
                self.result["round_trips"] = pressure_trace(before, recent, args.llm, row, self.result["adaptive"])
        elif scheduled:
            count = len(requests) if args.mode == "interrupt" else 0
            if self.result["hardware"]["platform"] == "Linux":
                self.result["checkpoints"] = linux_trace(before, recent, args.llm, row, count)
            else:
                transfers(before, recent, args.llm, row, count)
                roles = {args.llm: "llm", row: "renderer"}
                self.result["transfer_bytes"] = [
                    dict(role=roles[e["row"]], kind=e["kind"], ms=e["ms"],
                         **{k: e[k] for k in (
                             "bytes", "logical_bytes", "fill_bytes", "compared_bytes", "unchanged_bytes",
                             "zero_bytes", "delta_bytes", "preloaded_bytes", "gpu_checked_bytes", "readback_bytes", "file_bytes",
                         ) if type(e.get(k)) is int})
                    for e in fresh_transfers(before, recent)
                    if "bytes" in e and e["row"] in roles
                ]
            self.result["round_trips"] = count
        self.result["warmup_sha256"] = reference
        self.result["reply_sha256"] = [r[2] for r in replies]
        self.result["matches_warmup"] = all(d == reference for _, _, d in replies)
        for req, (first, end, digest) in zip(requests, replies, strict=True):
            req.update(
                first_token_ms=ms(first - start) - req["sent_ms"],
                completion_ms=ms(end - start) - req["sent_ms"],
                before_finish=end < finish,
            )
            if args.mode != "concurrent":
                require(req["before_finish"] == (args.mode in ("interrupt", "adaptive", "pressure")), "Reply missed render window.")
        self.result["total_ms"] = max(
            self.result["render_ms"], max(req["sent_ms"] + req["completion_ms"] for req in requests)
        )
        self.result["frame_sha256"] = self.frames(job)


def ms(seconds):
    return round(seconds * 1000)


def collect_tokens(reply):
    first = None
    text = []
    for line in reply:
        if not line.startswith(b"data:"):
            continue
        if line[5:].strip() == b"[DONE]":
            break
        chunk = json.loads(line[5:])
        if chunk.get("content"):
            if first is None:
                first = time.perf_counter()
            text.append(chunk["content"])
        if chunk.get("stop"):
            require(first is not None, "No text tokens returned.")
            return first, time.perf_counter(), sha("".join(text).encode())
    raise Refused("Incomplete local completion.")


def main(trial_type=Trial):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ctl", required=True, type=Path)
    parser.add_argument("--llm", required=True)
    parser.add_argument("--comfy", required=True)
    parser.add_argument("--workflow", required=True, type=Path)
    parser.add_argument("--node", default="14")
    parser.add_argument("--steps", type=int, nargs="+", default=[2])
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--mode", choices=["native", "concurrent", "sequential", "interrupt", "adaptive", "pressure"],
                        default="sequential", help="concurrent uses two standalone rows without sleep or unloading")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    args.ctl = args.ctl.resolve()
    result = dict(preview=not args.run, passed=False)
    report = None
    try:
        trial = trial_type(args, result)
        trial.plan()
        if args.run:
            require(
                args.report and 1 <= args.timeout <= 86400, "Provide a new report and bounded timeout."
            )
            reference = json.loads(args.reference.read_bytes()) if args.reference else None
            if reference is not None:
                require(
                    reference.get("passed")
                    and reference.get("mode") in ("native", "sequential")
                    and all(
                        reference.get(k) == result[k]
                        for k in (
                            "hardware",
                            "revision",
                            "graph_sha256",
                            "node",
                            "steps",
                            "cache_prompt",
                        )
                    ),
                    "Use a matching, successful uninterrupted reference.",
                )
            report = args.report.open("x", encoding="utf8")
            trial.run()
            if reference is not None:
                compare(reference, result)
            require(result["matches_warmup"], "Reply differs from warmup.")
            result["passed"] = True
        return 0
    except Exception as exc:
        result["failure"] = str(exc) if isinstance(exc, Refused) else type(exc).__name__
        return 1
    finally:
        raw = json.dumps(result, indent=2)
        if report:
            report.write(raw)
            report.close()
        print(raw)


if __name__ == "__main__":
    sys.exit(main())
