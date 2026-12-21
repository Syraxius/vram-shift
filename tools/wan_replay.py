"""Compare decoded Wan frames and standalone sampler traces. Reads local pilot outputs only."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.qualification import MODES, load_archive


def decode(folder, row):
    import numpy as np
    from PIL import Image

    frames = []
    files = sorted((folder / "nvsb").glob("wan_*.png"))
    if [f.name for f in files] != [f"wan_{i:05d}_.png" for i in range(1, 34)]:
        raise ValueError("Expected 33 numbered Wan frames")
    for file in files:
        with Image.open(file) as image:
            if image.size != (832, 480):
                raise ValueError("Wrong Wan dimensions")
            frames.append(np.asarray(image.convert("RGBA")))
    data = np.stack(frames)
    if sha256(data).hexdigest() != row["pixels_sha256"]:
        raise ValueError("Frames disagree with the pilot record")
    return data


def deltas(row):
    times = [e["ms"] for e in row["events"] if e["event"] == "step"]
    return [b - a for a, b in zip(times, times[1:])]


def compare_frames(a, b):
    import numpy as np

    changed = (a != b).any(axis=-1)
    diff = np.abs(a[:, :, :, :3].astype(np.int16) - b[:, :, :, :3])
    return dict(pixels=changed.size, changed=int(changed.sum()),
                changed_by_frame=changed.sum(axis=(1, 2)).tolist(),
                mean_absolute_rgb=round(float(diff.mean()), 6), max_absolute_rgb=int(diff.max()))


def describe(folder):
    data = json.loads((folder / "inputs.json").read_bytes())
    data.pop("runner", None)
    flags = data["comfy_flags"]
    reserve = float(flags.pop(flags.index("--reserve-vram") + 1))
    probe = data.pop("batch_probe")
    return data, reserve, probe


def report(matrix, pilots, order="llm-image", trial=0):
    base, reserve, probe = describe(matrix)
    original = [r for r in load_archive(matrix) if r["trial"] == trial and r["order"] == order]
    if (probe is not None or base["solo_hold_mib"] or len(original) != len(MODES) or
            {r["mode"] for r in original} != set(MODES)):
        raise ValueError("Expected a single uninstrumented comparison")
    frames, summaries, restores = {}, {}, {}
    for row in original:
        if row["workload"] != "wan":
            raise ValueError("Unexpected reference group")
        mode = row["mode"]
        folder, = matrix.glob(f"{order}-{trial}-{mode}-*")
        images = decode(folder, row)
        if mode in ("solo", "managed"):
            frames[mode] = images
        summaries[mode] = row["pixels_sha256"]
        if mode != "solo":
            restores[mode] = row["restored_bytes"]
    solo = next(r for r in original if r["mode"] == "solo")
    result = dict(schema=1, gpu=base["gpu"], torch=base["torch"], comfy=base["comfy"],
                  workflow_sha256=base["sha256"]["wan.json"], original_manifest=solo["manifest"],
                  order=order, trial=trial, context=solo["context"], reserve_gib=reserve, original_rgba=summaries, original_restored_bytes=restores,
                  solo_intervals_ms=deltas(solo),
                  difference=compare_frames(frames["solo"], frames["managed"]), replays=[])
    for path in pilots:
        data, reserve, probe = describe(path)
        row, = load_archive(path)
        if data != base or row["trial"] != 0 or any(row[key] != solo[key] for key in ( "workload", "order", "context")):
            raise ValueError("Replay inputs differ beyond the reserve and diagnostic probe")
        mode = row["mode"]
        folder = path / f"{order}-{mode}-0"
        decode(folder, row)
        info = dict(mode=mode, reserve_gib=reserve, probe=probe, manifest=row["manifest"],
                    pixels_sha256=row["pixels_sha256"], intervals_ms=deltas(row), metrics=row["metrics"])
        if probe is not None:
            info["samples"] = [json.loads(line) for line in (folder / "batches.jsonl").read_bytes().splitlines()]
        if mode == "interrupt":
            info.update(token_digest=row["token_digest"], reply_digest=row["reply_digest"],
                        restored_bytes=row["restored_bytes"], retries=row["retries"])
        result["replays"].append(info)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path, help="First failed Wan group directory")
    parser.add_argument("pilots", type=Path, nargs="+", help="One pilot directory per replay")
    parser.add_argument("--order", choices=["llm-image", "image-llm"], default="llm-image")
    parser.add_argument("--trial", type=int, default=0)
    args = parser.parse_args()
    print(json.dumps(report(args.original, args.pilots, args.order, args.trial), indent=2))
