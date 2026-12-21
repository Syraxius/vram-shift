"""Opt-in Linux Basalt check against a dedicated two-row catalog."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import urllib.request


def exercise(kit, result):
    result["revision"] = json.loads((kit / "manifest.json").read_bytes())["revision"]
    result["manifest_sha256"] = hashlib.sha256((kit / "manifest.json").read_bytes()).hexdigest()

    def op(name, **args):
        out = subprocess.run([kit / "vramshiftctl", "--desktop"], stdout=subprocess.PIPE,
            input=json.dumps(dict(op=name,**args)).encode(), timeout=800).stdout
        data = json.loads(out)
        if "error" in data:
            raise RuntimeError(data["error"])
        return data["result"]

    def rows():
        return {item["app"]["Id"]: item for item in op("list")["rows"]}

    initial = rows()
    if set(initial) != {"q","b"} or any(r["status"] != "Stopped" for r in initial.values()):
        raise ValueError("Use a dedicated profile with both servers stopped")
    if initial["b"]["app"]["Adapter"] != "basalt" or initial["q"]["app"]["Adapter"] != "llama":
        raise ValueError("Expected Basalt and llama.cpp rows")
    started = {}

    def post(row, path, body):
        url = "http://127.0.0.1:" + str(initial[row]["port"]) + path
        req = urllib.request.Request(url,json.dumps(body).encode(),{"Content-Type":"application/json"})
        return json.load(urllib.request.urlopen(req,timeout=320))

    def answer():
        response = post("b","/v1/chat/completions",dict(model="test",messages=[
            dict(role="user",content="Say only hello.")],temperature=0,max_tokens=24,enable_thinking=False))
        text = response["choices"][0]["message"]["content"]
        if not text.strip():
            raise RuntimeError("Empty Basalt completion")
        return hashlib.sha256(text.encode()).hexdigest()

    def start(row):
        op("start", id=row, revision=op("list")["revision"])
        started[row] = rows()[row]["instance"]

    try:
        start("b")
        result["first"] = answer()
        start("q")
        if not post("q","/completion",dict(prompt="Hello!",n_predict=6,temperature=0))["content"]:
            raise RuntimeError("Empty llama.cpp completion")
        result["second"] = answer()
        snapshot = op("list")
        result["events"] = snapshot["events"]
        if not any(e["action"]=="Restored" and e["row"]=="b" for e in result["events"]):
            raise RuntimeError("Missing Basalt restore")
        if any(row["instance"]["token"] != started[row["app"]["Id"]]["token"] for row in snapshot["rows"]):
            raise RuntimeError("Worker changed")
        if result["first"] != result["second"]:
            raise RuntimeError("Basalt completion changed")
    finally:
        for row, instance in started.items():
            op("stop", id=row, token=instance["token"])
    result["passed"] = not any(r["instance"] for r in rows().values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kit",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args = parser.parse_args()
    if not os.environ.get("XDG_CONFIG_HOME") or args.out.exists():
        parser.error("Choose a dedicated profile and a new output path")
    result = dict(schema=1,passed=False)
    try:
        exercise(args.kit.resolve(), result)
    finally:
        args.out.write_text(json.dumps(result,indent=2) + "\n")
    print("Passed" if result["passed"] else "Incomplete")
