"""Private developer experiment for Windows. Use a separate staging directory with
the --costs DLL as nvsb-apps.dll. Never ship this instrumented DLL in a kit."""
import argparse
import json
import uuid
from types import SimpleNamespace

from lab import Lab
from matrix import desktop_busy, exclusive
import pilot


def counters(log):
    for line in reversed(log.read_text(errors="replace").splitlines()):
        if line.startswith("VRAMSHIFT_COSTS "):
            hz, *ticks, submissions, queries = map(int, line.split()[1:])
            labels = ["gate", "context", "snapshot", "map", "release", "query", "poll", "transfer"]
            if len(ticks) != len(labels) or hz <= 0:
                raise ValueError("Incomplete profiler record")
            return dict(submissions=submissions, queries=queries,
                        cpu_elapsed_ms={k: round(t*1000/hz, 3) for k,t in zip(labels,ticks)})
    raise ValueError("No profiler data. Build with --inference --costs first.")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--execute", required=True, action="store_true")
    args.add_argument("--workload", choices=["wan", "qwen"], default="qwen")
    args.add_argument("--reserve", type=float, default=8.5)
    args.add_argument("--pins", type=lambda x: None if x=="auto" else int(x), nargs="+", default=[None, 0])
    args.add_argument("--interrupt", action="store_true")
    opts = args.parse_args()
    settings = SimpleNamespace(workload=opts.workload, context=16384, lean=pilot.BUILD/"vramshift-policy.exe",
        budget=19456, profile=True, pins=None, partial=False, wan=pilot.WAN, cpu_check=False,
        reserve_vram=opts.reserve if opts.workload=="wan" else None, solo_hold_mib=0)
    out = pilot.BUILD/("costs-"+uuid.uuid4().hex)
    out.mkdir()
    print(out, flush=True)
    manifest = pilot.manifest(settings)
    (out/"inputs.json").write_text(json.dumps(manifest,indent=2))
    reference = None
    for i,pins in enumerate(["solo",*opts.pins]):
        mode = "solo" if i==0 else ("interrupt" if opts.interrupt else "managed")
        settings.pins = None if not i else pins
        folder = out/str(i)
        folder.mkdir()
        row = dict(workload=opts.workload, context=settings.context, order="llm-image", mode=mode, trial=i)
        trial = Lab("Profiling", 1)
        # Avoid changing the tray's development-run progress during this test.
        trial.status = folder/"progress.json"
        with exclusive(trial.root):
            if not trial.ready(mode,busy=desktop_busy):
                raise InterruptedError()
            pilot.trial(row, settings, folder)
        (folder/"row.json").write_text(json.dumps(row))
        reference = reference or row["pixels_sha256"]
        if row["pixels_sha256"] != reference:
            raise ValueError("Different pixels")
        summary = dict(mode=mode, pins=pins, pixels_sha256=reference, **row["metrics"])
        if i:
            summary.update(counters(folder/"inference-image-managed.log"))
        with (out/"results.jsonl").open("a") as f:
            print(json.dumps(summary),file=f)
        print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
