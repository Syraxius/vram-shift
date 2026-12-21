"""Opt-in qualification using a dedicated profile, two direct servers and loopback clients."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.parse
import urllib.request

from PIL import Image


def query(port, path, body=None):
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
        json.dumps(body).encode() if body else None, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=360) as reply:
        if path.startswith("/view?"):
            with Image.open(io.BytesIO(reply.read())) as image:
                return hashlib.sha256(image.convert("RGB").tobytes()).hexdigest()
        return json.load(reply)


def render(port, graph, on_submit=None):
    job = query(port, "/prompt", {"prompt": graph})["prompt_id"]
    if on_submit:
        on_submit(job)
    for _ in range(600):
        entry = query(port, "/history/" + job).get(job)
        if entry:
            if entry["status"]["status_str"] != "success":
                raise RuntimeError("Renderer failed")
            return [query(port, "/view?" + urllib.parse.urlencode(f))
                    for out in entry["outputs"].values() for f in out.get("images", [])]
        time.sleep(1)
    raise TimeoutError("Renderer did not finish")


def exercise(kit, report, order):
    report["revision"] = json.loads((kit / "manifest.json").read_bytes())["revision"]
    report["manifest_sha256"] = hashlib.sha256((kit / "manifest.json").read_bytes()).hexdigest()

    def op(name, **args):
        response = json.loads(subprocess.run([kit / "vramshiftctl", "--desktop"], stdout=subprocess.PIPE,
                              input=json.dumps(dict(op=name, **args)).encode(), timeout=800).stdout)
        if "error" in response:
            raise RuntimeError(response["error"])
        return response["result"]

    def listed():
        return {r["app"]["Id"]: r for r in op("list")["rows"]}

    rows = listed()
    if set(rows) != {"q", "img"} or any(r["status"] != "Stopped" for r in rows.values()):
        raise ValueError("Use a clean, dedicated two-row q/img profile")
    llm, image = rows["q"]["port"], rows["img"]["port"]
    started = {}

    def ask():
        answer = query(llm, "/completion", dict(prompt="Hello!", n_predict=6, temperature=0))
        if not answer["content"]:
            raise RuntimeError("Empty reply")
        report["replies"].append(hashlib.sha256(answer["content"].encode()).hexdigest())

    def watch(job):
        instance = hashlib.sha256(started["img"]["token"].encode()).hexdigest()
        event = json.loads(subprocess.check_output(
            [kit / "vramshiftctl", "watch", "img", "--instance", instance,
             "--prompt", job, "--timeout", "600"], timeout=615))["result"]
        if event != dict(event="completed", id="img", instance_id=instance, prompt_id=job):
            raise RuntimeError("Missing or incorrect job completion")
        report.setdefault("watch", []).append(event["event"])

    def stop(row):
        op("stop", id=row, token=started[row]["token"])
        del started[row]

    try:
        for row in order:
            op("start", id=row, revision=op("list")["revision"])
            started[row] = listed()[row]["instance"]
            if row == "q":
                ask()
        ask()
        for name, frames in (("wan", 9), ("qwen", 1)):
            graph = json.loads((Path(__file__).resolve().parents[1] / "workflows" / (name+".json")).read_bytes())
            if name == "wan":
                graph["1"]["inputs"]["unet_name"] = "wan2.1_t2v_1.3B_fp16.safetensors"
                graph["9"]["inputs"].update(length=9, width=320, height=192)
                graph["14"]["inputs"]["steps"] = 5
            hashes = render(image, graph, watch)
            if len(hashes) != frames:
                raise RuntimeError("Incorrect frame count")
            report[name] = hashes
            ask()
        snapshot = op("list")
        # The guardian can outlive its last worker briefly. Frame the report
        # at this run's first confirmed launch, excluding prior sessions.
        events = snapshot["events"]
        begin = max(i for i,e in enumerate(events) if e["action"] == "Started" and e["row"] == order[0])
        report["events"] = events[begin:]
        if [e["row"] for e in report["events"] if e["action"] == "Started"] != order:
            raise RuntimeError("Incorrect startup sequence")
        if not all(any(e["row"] == row and e["action"] == "Restored" for e in report["events"])
                   for row in order):
            raise RuntimeError("Missing restore")
        if any(r["instance"]["token"] != started[r["app"]["Id"]]["token"] or
               r["instance"]["pid"] != started[r["app"]["Id"]]["pid"] for r in snapshot["rows"]):
            raise RuntimeError("Worker was replaced")
        report["same_instances"] = True
        stop("img")
        ask()
        if len(set(report["replies"])) != 1:
            raise RuntimeError("Greedy completion changed")
        stop("q")
        report["passed"] = not any(r["instance"] for r in listed().values())
    finally:
        for row in list(started):
            stop(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reverse", action="store_true")
    args = parser.parse_args()
    if not os.getenv("XDG_CONFIG_HOME") or args.out.exists():
        parser.error("Choose an isolated XDG_CONFIG_HOME and a new report path")
    result = dict(schema=1, passed=False, replies=[], order=["img","q"] if args.reverse else ["q","img"])
    try:
        exercise(args.kit.resolve(), result, result["order"])
    finally:
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    print("Passed" if result["passed"] else "Incomplete")
