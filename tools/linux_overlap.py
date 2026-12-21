"""Send a direct request after observing a running ComfyUI job on Linux."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from linux_pair import query, render


def run(kit, reference, result):
    def action(name, **args):
        data = json.loads(subprocess.run(
            [kit / "vramshiftctl", "--desktop"], stdout=subprocess.PIPE,
            input=json.dumps(dict(op=name,**args)).encode(), timeout=800).stdout)
        if "error" in data:
            raise RuntimeError(data["error"])
        return data["result"]

    def rows():
        return {r["app"]["Id"]: r for r in action("list")["rows"]}

    result["revision"] = json.loads((kit/"manifest.json").read_bytes())["revision"]
    if result["revision"] != reference["revision"] or not reference["passed"]:
        raise ValueError("Use a successful pair run for this build")
    initial = rows()
    if set(initial) != {"q", "img"} or any(r["status"] != "Stopped" for r in initial.values()):
        raise ValueError("Use an idle two-row test profile")
    llm, image = initial["q"]["port"], initial["img"]["port"]
    graph = json.loads((Path(__file__).resolve().parents[1]/"workflows/wan.json").read_bytes())
    graph["1"]["inputs"]["unet_name"] = "wan2.1_t2v_1.3B_fp16.safetensors"
    graph["9"]["inputs"].update(length=9,width=320,height=192)
    graph["14"]["inputs"]["steps"] = 5
    started = {}
    try:
        for name in ("q", "img"):
            action("start",id=name,revision=action("list")["revision"])
            started[name] = rows()[name]["instance"]["token"]
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool:
            frames = pool.submit(render, image, graph)
            while not query(image,"/queue")["queue_running"]:
                if frames.done() or time.monotonic() - start > 30:
                    raise RuntimeError("Missed running job")
                time.sleep(.1)
            time.sleep(1)
            if not query(image,"/queue")["queue_running"]:
                raise RuntimeError("Job ended before request")
            result["request_ms"] = round(1000*(time.monotonic()-start))
            answer = query(llm,"/completion",dict(prompt="Hello!", n_predict=6, temperature=0))
            result["answer_ms"] = round(1000*(time.monotonic()-start))
            result["reply"] = hashlib.sha256(answer["content"].encode()).hexdigest()
            result["frames"] = frames.result(timeout=300)
        result["events"] = action("list")["events"]
        result["same_instances"] = all(r["instance"]["token"] == started[k] for k,r in rows().items())
        if (result["frames"] != reference["wan"] or result["reply"] != reference["replies"][0]
                or not result["same_instances"] or not any(e["action"] == "Restored" and
                    e["row"] == "q" for e in result["events"])):
            raise RuntimeError("Overlap diverged")
    finally:
        for name, token in started.items():
            action("stop",id=name,token=token)
    result["passed"] = True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--kit",type=Path,required=True)
    parser.add_argument("--reference",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    if not os.getenv("XDG_CONFIG_HOME") or args.out.exists():
        parser.error("Choose a dedicated profile and a new report path")
    result = dict(schema=1,passed=False)
    try:
        run(args.kit.resolve(), json.loads(args.reference.read_bytes()), result)
    finally:
        args.out.write_text(json.dumps(result, indent=2) + "\n")
