"""Turn a local paired check into a small, reviewable report. No upload."""
import argparse
import json
from pathlib import Path
import re
from statistics import median

if __package__:
    from .check_stack import compare, require, Refused
else:
    from check_stack import compare, require, Refused


def integer(n):
    require(type(n) is int and 0 <= n < 10**9, "Unexpected metric")
    return n


def public_pair(control, trial):
    require(control["mode"] == "sequential" and trial["mode"] == "interrupt",
            "Use sequential and interrupt records in that order")
    compare(control, dict(trial))
    hw = trial["hardware"]
    platform = hw["platform"]
    require(platform in ("Windows","Linux") and re.fullmatch(r"[0-9a-f]{40}",trial["revision"])
            and re.fullmatch(r"[0-9.]{3,32}",hw["driver"]) and
            re.fullmatch(r"NVIDIA [a-zA-Z0-9 .()-]{1,72}", hw["gpu"]), "Check hardware identity")
    require(trial.get("matches_control") is True and trial.get("schema") == control.get("schema") == 1,
            "Use a verified control pair")
    steps = trial["steps"]
    require(all(integer(step) > 0 for step in steps) and sorted(set(steps)) == steps, "Invalid steps")
    n = len(steps)
    frames = trial["frame_sha256"]
    require(0 < n <= 64 and frames and len(trial["reply_sha256"]) == n and
            all(re.fullmatch("[a-f0-9]{64}",h) for h in [*frames,*trial["reply_sha256"],trial["graph_sha256"]]),
            "Missing output evidence")
    output = dict(schema=1, revision=trial["revision"], os=platform, gpu=hw["gpu"],
                  driver=hw["driver"], total_mib=integer(hw["total_mib"]), frames=len(frames),
                  verified_interruptions=n)
    for row in (control,trial):
        paused = row is trial
        require(all(row[k] is True for k in ("passed","same_instances","cleanup_complete","matches_warmup"))
                and row["preview"] is False and integer(row["round_trips"]) == (n if paused else 0),
                "Incomplete handoff")
        require(row["reply_sha256"] == [row["warmup_sha256"]] * n, "Warmup mismatch")
        requests = row["requests"]
        render = integer(row["render_ms"])
        require(len(requests) == n and [r["step"] for r in requests] == steps, "Missing requests")
        # Earlier schema 1 traces stored only the individual finish times.
        total = max(render, *(integer(r["sent_ms"]) + integer(r["completion_ms"]) for r in requests))
        require(integer(row.get("total_ms", total)) == total, "Inconsistent total")
        require(0 < render and all(
            integer(r["sent_ms"]) <= render and
            (r["sent_ms"] + integer(r["completion_ms"]) <= render if paused else
             r["sent_ms"] + integer(r["first_token_ms"]) >= render) for r in requests),
            "Reply outside expected window")
        require(all(r["before_finish"] is paused and
                    integer(r["first_token_ms"]) <= r["completion_ms"] for r in requests)
                and all(a["sent_ms"] < b["sent_ms"] for a,b in zip(requests, requests[1:])),
                "Missing or inconsistent requests")
        output[row["mode"]] = dict(median_first_ms=median(r["first_token_ms"] for r in requests),
                                   render_ms=render, total_ms=total)
    return output


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("control",type=Path)
    ap.add_argument("trial",type=Path)
    args = ap.parse_args()
    try:
        result = public_pair(json.loads(args.control.read_bytes()), json.loads(args.trial.read_bytes()))
    except (KeyError, TypeError, ValueError, OSError, Refused):
        ap.error("Cannot verify matching successful sequential and interruption reports. Review them locally.")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
