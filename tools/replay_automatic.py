"""Validate the matched automatic-sharing runs and report average pair totals."""
import json
import math
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1] / "evidence"


def require(condition):
    if not condition:
        raise ValueError("Invalid automatic sharing comparison")


def validate(runs, buffers, warm=False):
    require(len(runs) == 6 and len(buffers) == (4 if warm else 8))
    old, new = (r["library"] for r in runs[1:3])
    require(len(bytes.fromhex(old)) == len(bytes.fromhex(new)) == 32 and new != old)
    require([r["library"] for r in runs] == ["native", old, new, new, old, "native"])
    reference = {}
    totals = {}
    for r in runs:
        key = r["library"]
        require(len(r["samples"]) == 6)
        if key == "native":
            require(r["initial"] == r["final"] == [])
        else:
            require(r["initial"] == [1, 1] and len(r["final"]) == 2)
            if warm:
                require(r["before"] == [3, 3])
                if key == new:
                    require(r["final"] == r["before"])
                else:
                    require(min(r["final"]) > 3)
            else:
                require(min(r["final"]) >= 4)
        if warm:
            require(len(r["prime"]) == 4)
            for i, row in enumerate(r["prime"]):
                require(row["client"] == i % 2 and row["prompt"] == 10+i)
                require(math.isfinite(row["ms"]) and row["ms"] > 0)
                require(len(bytes.fromhex(row["digest"])) == 32)
                require(reference.setdefault(10+i, row["digest"]) == row["digest"])
                totals[key, "prime"] = totals.get((key, "prime"), 0) + row["ms"] / 2
        for idx, sample in enumerate(r["samples"]):
            scenario = "alternating" if idx < 3 else "simultaneous"
            require(sample["scenario"] == scenario and len(sample["replies"]) == 2)
            elapsed = sample["elapsed_ms"]
            require(math.isfinite(elapsed) and elapsed > 0)
            for who, reply in enumerate(sample["replies"]):
                prompt = (31 if idx < 3 else 51) + 2 * (idx % 3) + who
                require(reply["client"] == who and reply["prompt"] == prompt)
                require(0 < reply["ms"] <= elapsed + .001)
                digest = reply["digest"]
                require(len(bytes.fromhex(digest)) == 32 and reference.setdefault(prompt, digest) == digest)
            totals[key, scenario] = totals.get((key, scenario), 0) + elapsed / 2
    for i, row in enumerate(buffers):
        require(len(row["step_ms"]) > 0 and all(math.isfinite(t) and t > 0 for t in row["step_ms"]))
        if warm:
            require(row["library"] == new)
            require(row["scenario"] == ("growth", "exit", "third", None)[i])
            require(row["verified_bytes"] == row["mib"] * (2, 1, 3, 2)[i] * 2**20)
            if i < 3:
                require(row["mib"] == 64 and len(row["step_ms"]) == 6)
                if i != 1:
                    require(len(row["turns"]) == 2 and max(row["turns"]) >= 4)
                else:
                    require(row["turns"] == [3])
            else:
                require(row["mib"] in (12544, 4352) and row["turns"] == [4, 4] and len(row["step_ms"]) == 4)
            continue
        mib = 16 if i < 4 else 512
        require(row["mib"] == mib and row["verified_bytes"] == 2 * mib * 2**20)
        require(row["turns"] == [7, 7] and row["library"] == [old, new, new, old][i % 4])
        require(len(row["step_ms"]) == 10)
    for key in ("native", old, new):
        if warm:
            yield key[:8], [round(totals[key, s], 2) for s in ("prime", "alternating", "simultaneous")], []
            continue
        yield key[:8], [round(totals[key, s], 2) for s in ("alternating", "simultaneous")], [
            round(statistics.median(t for r in buffers if r["mib"] == mib and r["library"] == key
                                    for t in r["step_ms"]), 2) for mib in (16, 512) if key != "native"]


def records(name):
    return list(map(json.loads, (ROOT / f"auto-{name}.jsonl").read_text().splitlines()))


def verify_solo(rows, fixed=False, bypass=False):
    """Compare real model streams only within an identical experiment."""
    require(len(rows) in (4, 6))
    middle = [r["library"] for r in rows[1:len(rows)//2]]
    require(len(set(middle)) == len(middle))
    require(all(len(bytes.fromhex(k)) == 32 for k in middle))
    order = ["native", *middle]
    require([r["library"] for r in rows] == order + order[::-1])
    controls = ("suite", "threads", "context", "cpu_experts")
    targets = {"original": 6, "short": 12}
    if fixed or bypass:
        require(fixed != bypass and len(rows) == 6)
        require(rows[0]["suite"] == "short" and rows[0]["fit"] is bypass)
        require((rows[0]["context"], rows[0]["cpu_experts"], rows[0]["threads"]) == (4096, 19, 4))
    for row in rows:
        receipt = row.get("registration")
        if bypass and row["library"] == middle[-1]:
            require(isinstance(receipt, dict) and receipt.get("bypassed") is True)
            n = receipt.get("observed")
            require(type(n) is int and 64 < n < 2**64)
            require(receipt == {"bypassed": True, "observed": n, "queries": 64 + (n - 64)//128})
        elif fixed and row["library"] == middle[-1]:
            require(isinstance(receipt, dict) and receipt.get("released") is True)
            require(set(receipt) == {"released", "bytes", "extent"})
            require(receipt["bytes"] == 28852861568)
            require(receipt["extent"] == (receipt["bytes"] + 4095)//4096 * 4096)
        else:
            require(receipt is None)
        require(all(row[k] == rows[0][k] for k in controls))
        require(row.get("fit", False) == rows[0].get("fit", False))
        require(len(row["samples"]) == targets.get(row["suite"]))
        require(math.isfinite(row["ready_ms"]) and row["ready_ms"] > 0)
        require(len({s["prompt"] for s in row["samples"]}) == len(row["samples"]))
        for a, b in zip([row["warmup"], *row["samples"]],
                        [rows[0]["warmup"], *rows[0]["samples"]]):
            require(a["digest"] == b["digest"] and len(bytes.fromhex(b["digest"])) == 32)
            require(a["prompt_tokens"] == b["prompt_tokens"] > 0)
            require(math.isfinite(a["total_ms"]) and 0 < a["ttft_ms"] <= a["total_ms"])
        for a, b in zip(row["samples"], rows[0]["samples"]):
            require(a["count"] == b["count"] == 96 and a["prompt"] == b["prompt"])
            require(len(bytes.fromhex(a["prompt"])) == 32)
    return {k[:8]: [round(statistics.mean(sum(s[metric] for s in row["samples"])
                                           for row in rows if row["library"] == k), 2)
                    for metric in ("ttft_ms", "total_ms")] for k in order}


def verify_sampling(active, bypass):
    """Match the two engine settings without confusing their different outputs."""
    results = verify_solo(active, fixed=True), verify_solo(bypass, bypass=True)
    require([r["library"] for r in active] == [r["library"] for r in bypass])
    pairs = zip(active[0]["samples"], bypass[0]["samples"])
    changes = []
    for index, (a, b) in enumerate(pairs, 1):
        require(a["prompt"] == b["prompt"] and a["prompt_tokens"] == b["prompt_tokens"])
        if a["digest"] != b["digest"]:
            changes.append(index)
    return results, changes


def verify_render(rows):
    """Match the original servers' replies and all decoded frames across both orders."""
    require(len(rows) == 8)
    old, new = (r["library"] for r in rows[:2])
    require(len(bytes.fromhex(old)) == len(bytes.fromhex(new)) == 32 and old != new)
    require([r["library"] for r in rows] == [old, new, new, old, new, old, old, new])
    require(all(len(r["renders"]) == 2 and len(r["replies"]) == 4 for r in rows))
    answer = rows[0]["replies"][0]["digest"]
    pixels = rows[0]["renders"][0]["rgb"]
    require(len(bytes.fromhex(answer)) == len(bytes.fromhex(pixels)) == 32)
    for r in rows:
        reference, live = r["renders"]
        require(reference["step"] is None and live["step"] == 6)
        require(reference["turns"] == [1, 1] and live["turns"] == [3, 3] and r["final"] == [4, 3])
        require(all(s["frames"] == 9 and s["rgb"] == pixels for s in r["renders"]))
        require(all(s["tokens"] == 16 and s["digest"] == answer for s in r["replies"]))
        require(all(math.isfinite(s["ms"]) and s["ms"] > 0 for s in r["replies"] + r["renders"]))
        require(r["replies"][2]["ms"] < live["ms"])
    return {key[:8]: [round(statistics.mean(r[field][index]["ms"] for r in rows
                                            if r["library"] == key), 2)
                      for field, index in (("renders", 0), ("replies", 2), ("renders", 1))]
            for key in (old, new)}


def verify_dispatch(rows):
    require(len(rows) == 6)
    old, new = (r["library"] for r in rows[1:3])
    require(len(bytes.fromhex(old)) == len(bytes.fromhex(new)) == 32 and old != new)
    require([r["library"] for r in rows] == ["native", old, new, new, old, "native"])
    columns = ("single_ns", "four_ns", "launch_ns")
    for row in rows:
        require(len(row["samples"]) == 5)
        for sample in row["samples"]:
            require(sample["increments"] == 20000)
            require(all(math.isfinite(sample[k]) and sample[k] > 0 for k in columns))
    return {lib[:8]: [round(statistics.median(s[k] for r in rows if r["library"] == lib
                                              for s in r["samples"]), 2) for k in columns]
            for lib in ("native", old, new)}


def verify_recovery(rows):
    """Include the cost of rebuilding confidence after a transient allocation."""
    require(len(rows) == 7)
    old, new = (r["library"] for r in rows[1:3])
    require(len(bytes.fromhex(old)) == len(bytes.fromhex(new)) == 32 and old != new)
    order = ["native", old, new]
    require([r["library"] for r in rows] == order + order[::-1] + [new])
    for index, row in enumerate(rows):
        churn = index == 6
        require(row["scenario"] == ("churn" if churn else "recovery"))
        require(row["mib"] == (64 if churn else 256) and len(row["allocations"]) == 2)
        require(row["verified_bytes"] == 2 * row["mib"] * 2**20)
        steps = row["recovery"]
        require(len(row["step_ms"]) == 6 and len(steps) == 8)
        require(all(math.isfinite(t) and t > 0 for t in row["step_ms"] + [s["ms"] for s in steps]))
        history = [s["turns"] for s in steps] + [row["turns"]]
        if row["library"] == "native":
            require(all(h == [] for h in history))
            continue
        require(all(len(h) == 2 and all(type(n) is int and n > 3 for n in h) for h in history))
        for counters in zip(*history):
            changes = [b - a for a, b in zip(counters, counters[1:])]
            if churn or row["library"] == old:
                # Exclusive clients must restore for every pair including readback.
                require(changes == [1] * 8)
            else:
                # At least two new grants, then no more transfers through readback.
                n = sum(changes)
                require(2 <= n <= 5 and changes == [1] * n + [0] * (8 - n))
    return {lib[:8]: round(statistics.mean(sum(s["ms"] for s in r["recovery"])
                                           for r in rows[:-1] if r["library"] == lib), 2)
            for lib in order}


def verify_sparse(pair, mixed, pressure):
    """Check fresh orders, complete native references and every output digest."""
    require(len(pair) == 6 and len(mixed) == 5 and len(pressure) == 6)
    old, new = (r["library"] for r in pair[1:3])
    require(len(bytes.fromhex(old)) == len(bytes.fromhex(new)) == 32 and old != new)
    require([r["library"] for r in pair] == ["native", old, new, new, old, "native"])
    require([r["library"] for r in mixed] == ["native", old, new, new, old])
    totals = {}
    check_sparse_runs(pair, False, totals, (3, 3, 3, 3))
    check_sparse_runs(mixed, True, totals)
    check_sparse_pressure(pressure, new)
    return {(mixed, label): [None if label == "native" else round(v[0], 3),
                             None if mixed else round(v[1], 3), round(v[2], 3), round(v[3], 3)]
            for (mixed, label), v in totals.items()}


def check_sparse_runs(runs, different, totals, grants=(), *, linux=False):
    """Require each reported grant count. Preserve re-parks in pressure recordings."""
    expected_grants = iter(grants)
    expected = {}

    def reply(row, client, prompt):
        require(row["client"] == client and row["prompt"] == prompt)
        require(math.isfinite(row["ms"]) and 0 < row["ms"])
        require(len(bytes.fromhex(row["digest"])) == 32)
        require(expected.setdefault(prompt, row["digest"]) == row["digest"])

    for r in runs:
        key = r["library"]
        contexts = [2048, 2048] if linux else [32768, 131072 if different else 32768]
        require(r["contexts"] == contexts)
        require(r["mixed"] is different and len(r["warmups"]) == 2)
        for i, row in enumerate(r["warmups"]):
            reply(row, i, 20+i)
        if different and key == "native":
            require(len(r["independent"]) == 12 and "samples" not in r)
            for i, row in enumerate(r["independent"]):
                client, n = divmod(i, 6)
                reply(row, client, (31 if n < 3 else 51) + 2*(n % 3) + client)
            continue
        require(len(r["prime"]) == (0 if different else 4) and len(r["samples"]) == 6)
        if key == "native":
            require(r["initial"] == r["before"] == r["final"] == [])
        else:
            require(r["initial"] == [1, 1])
            if linux:
                require("parked_commit" not in r)
            else:
                require(type(r["parked_commit"]) is int and r["parked_commit"] > 0)
            if different:
                require(r["before"] == [1, 1] and len(r["final"]) == 2 and min(r["final"]) >= 4)
            else:
                count = next(expected_grants, None)
                if count == (2, 1):
                    require(r["before"] == r["final"] == [2, 1] and r["resident"] == ["active", "active"])
                elif count == 2:
                    require(r["before"] == [2, 2] and r["resident"] == ["active", "active"])
                    require(r["final"] == [2, 2])
                else:
                    require(count is not None and count >= 3)
                    require(r["before"] == [3, 3] and r["final"] == [count, count])
        values = totals.setdefault((different, key[:8]), [0., 0., 0., 0.])
        values[0] += r.get("parked_commit", 0) / (2 * 2**30)
        for i, row in enumerate(r["prime"]):
            reply(row, i % 2, 10+i)
            values[1] += row["ms"] / 2
        for i, sample in enumerate(r["samples"]):
            require(sample["scenario"] == ("alternating" if i < 3 else "simultaneous"))
            elapsed = sample["elapsed_ms"]
            require(math.isfinite(elapsed) and elapsed > 0 and len(sample["replies"]) == 2)
            for j, row in enumerate(sample["replies"]):
                reply(row, j, (31 if i < 3 else 51) + 2*(i % 3) + j)
                require(row["ms"] <= elapsed + .001)
            values[2 + i//3] += elapsed / 2
    require(len(expected) == (14 if different else 18))
    require(next(expected_grants, None) is None)


def check_sparse_pressure(pressure, library):
    require(len(pressure) == 6 and len(bytes.fromhex(library)) == 32)
    for r, scenario, n in zip(pressure, ("growth", "third", "exit", "churn", "recovery", None),
                              (2, 3, 1, 2, 2, 2)):
        require(r["library"] == library and r["scenario"] == scenario and r["sparse"] is True)
        require(r["mib"] == 101 and r["verified_bytes"] == 101 * n * 2**20)
        require(len(r["step_ms"]) == 6 and all(math.isfinite(m) and m > 0 for m in r["step_ms"]))
        require(len(r["turns"]) == (1 if scenario == "exit" else 2))
        if scenario is None:
            require(r["turns"] == [3, 3])
        if scenario == "churn":
            require(min(r["turns"]) >= 10)


GRID_BASE = "049de2677bf03a899abb902e785e65e8d5fe30120ec90902a4daee2fb7e52319"
GRID_FILL = "e906a9ef2a3d6fc251123206c14ef98bd70ecc96f03ea7b79c8c63c9eddb74b6"
GRID_GUARD = "c375bca0a2a1d565c202a8bc5fa54da61a5774b5d70dbc142be234c7fc70f938"


def verify_grid(pilot, pair, mixed, pressure):
    """Retain each extra grant in the two independent ABBA runs."""
    old = GRID_BASE
    scan = "2cbe24c6d0a323fd9814eded4686ca7a693acabd3768328a4b5dfe25f3ca908e"
    new = GRID_FILL
    require(len(pressure) == 6)
    check_sparse_pressure(pressure, new)
    totals = {}
    for name, runs, build, counts in [("scan", pilot, scan, (3, 3, 6, 3)),
                                      ("pair", pair, new, (5, 3, 3, 3))]:
        require([r["library"] for r in runs] == ["native", old, build, build, old, "native"])
        values = {}
        check_sparse_runs(runs, False, values, counts)
        totals.update({(name, lib): v for (_, lib), v in values.items()})
    require([r["library"] for r in mixed] == ["native", old, new, new, old])
    values = {}
    check_sparse_runs(mixed, True, values)
    totals.update({("mixed", lib): v for (_, lib), v in values.items()})
    return {key: [round(x, 3) for x in row] for key, row in totals.items()}


def verify_votes(record, gpu):
    require(record["platform"] == {4070: "posix", 4090: "nt"}[gpu])
    require(record["kernel"] == "1b8e275d27ce402f69565472cdcb274c8c785c6f42540d70972f59815ee236a5")
    require(record["previous"] == "19d4e0fa2cca383a8a0a9b09ebf05f508a123713cc4f0479130accad2b729043")
    require((record["scans"], record["single_bit_tiles"], record["votes"],
             record["fill_votes"], record["corrupted_offsets"]) == (328, 9671, 38816, 67584, 65536))
    result = {}
    cases = [(n, dense) for n in (8, 32, 93, 128, 512) for dense in (False, True)]
    require(len(record["timings"]) == len(cases))
    for r, (n, dense) in zip(record["timings"], cases):
        require(r["tiles"] == n and r["dense"] is dense)
        require(r["slices"] == (256 // n if n < 128 else 1))
        for k in ("before", "after"):
            require(len(r[k]) == 10 and all(math.isfinite(t) and t > 0 for t in r[k]))
        result[n*2, "dense" if dense else "zero"] = [
            round(statistics.median(r[k]), 3) for k in ("before", "after")]
    return result



def verify_transfer(rows, mib=12544):
    require(len(rows) == 4)
    old, new = (r["library"] for r in rows[:2])
    require(len(bytes.fromhex(old)) == len(bytes.fromhex(new)) == 32 and old != new)
    require([r["library"] for r in rows] == [old, new, new, old])
    for row in rows:
        require(row["scenario"] is None and row["mib"] == mib and row["turns"] == [4, 4])
        require(row["verified_bytes"] == 2 * row["mib"] * 2**20)
        require(len(row["step_ms"]) == 4 and all(math.isfinite(t) and t > 0 for t in row["step_ms"]))
    return [statistics.mean(sum(r["step_ms"]) for r in rows if r["library"] == key)
            for key in (old, new)]


def grid_transfers(sparse, dense, fault):
    require(len(sparse) == len(dense) == 4)
    require([r["library"] for r in sparse] == [r["library"] for r in dense])
    require(sparse[0]["library"] == GRID_BASE)
    require(sparse[1]["library"] == GRID_FILL)
    require(all(r.get("sparse") is True for r in sparse) and all(not r.get("sparse") for r in dense))
    require(fault["library"] == "9547cfb5575fc6422dcfbf93daed1a2e84c51b6533e21f23b2d54ef3b697b6db")
    require(fault["detected"] == [[63, 768]] * 4 and fault["turns"] == [3, 3])
    require(fault["scenario"] is None and fault["mib"] == 101 and fault["sparse"] is True)
    require(fault["verified_bytes"] == 202 * 2**20)
    return verify_transfer(sparse), verify_transfer(dense)


def guarded_transfers(dense, sparse, models):
    """Reverse the launch order. Check model histories against direct CUDA."""
    timings = []
    for rows, holes in ((dense, False), (sparse, True)):
        require([r["library"] for r in rows] == [GRID_GUARD, GRID_BASE, GRID_BASE, GRID_GUARD])
        require(all(r.get("sparse", False) is holes for r in rows))
        guarded, baseline = verify_transfer(rows)
        timings.append((round(baseline, 3), round(guarded, 3)))
    require(len(models) == 2 and all(r["library"] == GRID_GUARD for r in models))
    for run, case in zip(models, ("pair", "mixed")):
        native = records(f"grid-{case}-4090")[0]
        require(native["library"] == "native")
        check_sparse_runs([native, run], case == "mixed", {}, (6,) if case == "pair" else ())
    return timings


def sparse_controls(dense, solo, pair):
    require(len(solo) == 6 and len(dense) == 4 and len(pair) == 6)
    require([r["library"] for r in solo] == [r["library"] for r in pair])
    require([r["library"] for r in dense] == [r["library"] for r in pair[1:-1]])
    require(all(r.get("fit") and r["cpu_experts"] == 19 and r["context"] == 4096 for r in solo))
    require(all(not r.get("sparse") for r in dense))
    return verify_transfer(dense), verify_solo(solo)


POLL = {
    4090: (GRID_GUARD, "0571895f27770677117af2f2c3533d6b85234f4cdda5166b78cc359f15f05818"),
    4070: ("333f50b2640e74b815a0f8fbcca90c4436d7abe7de2344a69e22b3c9270aec13",
           "cd2925458e28c3e27c17a23a10b71ca4b52ea08ad93c8b7e190f9b600e7d7619"),
}


def verify_poll(rows, models, gpu):
    old, new = POLL[gpu]
    require([r["library"] for r in rows] == [old] + [new] * 6)
    require([r["scenario"] for r in rows] == ["observe", "observe", "third", "growth", "exit", "recovery", "churn"])
    require(rows[0]["during_poll"] == ["parked"] * 2 and rows[1]["during_poll"] == ["active"] * 2)
    first = 4 if gpu == 4090 else 5
    stable = [7, 6] if gpu == 4090 else [7, 7]
    counters = [[4, 4], [3, 3], [4, 4], [first, first], [3], stable, [13, 13]]
    for r, final, n in zip(rows, counters, (2, 2, 3, 2, 1, 2, 2)):
        require(r["turns"] == final and r["mib"] == 101 and r["sparse"] is True)
        require(len(r["allocations"]) == max(n, 2) and r["verified_bytes"] == 101 * n * 2**20)
        require(len(r["step_ms"]) == 6 and all(math.isfinite(t) and t > 0 for t in r["step_ms"]))
    for r in rows[-2:]:
        steps = r["recovery"]
        require(len(steps) == 8 and all(math.isfinite(s["ms"]) and s["ms"] > 0 for s in steps))
        if r["scenario"] == "churn":
            history = [[i, i] for i in range(5, 13)]
        else:
            history = [[i, i] for i in range(first, 7)]
            history.extend([stable] * (8 - len(history)))
        require([s["turns"] for s in steps] == history)

    count = 5 if gpu == 4090 else 1
    require([r["library"] for r in models] == ["native"] + [new] * count)
    check_sparse_runs(models, False, {}, (3,) * count, linux=gpu == 4070)
    return 18 * count


IDLE = {
    4090: "f042e1718a4e5a832bc1beb0617a19df2f66ab353b3e52f5bf8bcab175313dea",
    4070: "ff56af1a2595f62ebcd48fbaec11fbe40ec4bab9a419e9705ec21ff4cc641429",
}


JOIN = {
    4090: "0bb3074cd28cd43a24a9826bdb39b2b4fa1b7a82dc68aab00f94b7ac9a419f5e",
    4070: "86d19afba493b06ce3fb59b98ed14929986606dbadf42edb785c256d3b9e889c",
}


def verify_idle_scenarios(rows, worker, joined=False):
    before = [2, 1 if joined else 2]
    require([r["scenario"] for r in rows] == ["observe", "third", "growth", "exit", "recovery", "churn"])
    for r, n in zip(rows, (2, 3, 2, 1, 2, 2)):
        require(r["library"] == worker and r["warm"] == before and r["sparse"] is True)
        require(r["mib"] == 101 and len(r["allocations"]) == max(n, 2))
        require(r["verified_bytes"] == 101 * n * 2**20)
        require(len(r["step_ms"]) == 6 and all(math.isfinite(t) and t > 0 for t in r["step_ms"]))
    require(rows[0]["during_poll"] == ["active", "active"] and rows[0]["turns"] == before)
    require(rows[1]["turns"] == [x + 1 for x in before] and rows[3]["turns"] == [2])
    require(len(rows[2]["turns"]) == 2 and all(b - a in (1, 2) for a, b in zip(before, rows[2]["turns"])))
    for r in rows[-2:]:
        steps = r["recovery"]
        require(len(steps) == 8 and all(math.isfinite(s["ms"]) and s["ms"] > 0 for s in steps))
        history = [s["turns"] for s in steps] + [r["turns"]]
        require(all(len(h) == 2 and all(type(n) is int for n in h) for h in history))
        for start, series in zip(before, zip(*history)):
            require(series[0] - start in (1, 2))
            diff = [b - a for a, b in zip(series, series[1:])]
            if r["scenario"] == "churn":
                require(diff == [1] * 8)
            else:
                n = sum(diff)
                require(2 <= n <= 4 and diff == [1] * n + [0] * (8-n))


def verify_idle(models, gates, pressure, gpu, joined=False):
    old, new = (IDLE[gpu], JOIN[gpu]) if joined else (POLL[gpu][1], IDLE[gpu])
    order = [old, new, new, old]
    require([r["library"] for r in models] == ["native", *order, "native"])
    totals = {}
    counts = (2, (2, 1), (2, 1), 2) if joined else (3, 2, 2, 3)
    check_sparse_runs(models, False, totals, counts, linux=gpu == 4070)
    verify_idle_scenarios(gates, new, joined)
    if gpu == 4070:
        require([r["library"] for r in pressure] == order)
        require(all(not r.get("sparse") for r in pressure))
        old_ms, new_ms = verify_transfer(pressure, 4352)
    else:
        require([r["library"] for r in pressure] == ["native", *order])
        expected = [6, 5, 6, 5] if joined else [5] * 4
        require([r["final"] for r in pressure[1:]] == [[6, n] for n in expected])
        check_sparse_runs(pressure, True, totals)
        old_ms, new_ms = (sum(totals[True, lib[:8]][2:]) for lib in (old, new))
    return {lib[:8]: (round(totals[False, lib[:8]][1], 3), round(sum(totals[False, lib[:8]][2:]), 3))
            for lib in ("native", old, new)}, (round(old_ms, 3), round(new_ms, 3))


def read(gpu, warm=False):
    labels = ("pair", "pressure") if warm else ("inference", "turns")
    return [records(f"{label}-{gpu}") for label in labels]


if __name__ == "__main__":
    for gpu in (4070, 4090):
        print(gpu, "one restore, first four replies, next twelve and pressure controls ms",
              verify_idle(*(records(f"join-{case}-{gpu}") for case in ("models", "gates", "pressure")), gpu, True))
        print(gpu, "first four replies, next twelve and pressure controls ms",
              verify_idle(*(records(f"idle-{case}-{gpu}") for case in ("models", "gates", "pressure")), gpu))
        print(gpu, "matched replies after poll fix",
              verify_poll(records(f"poll-{gpu}"), records(f"poll-models-{gpu}"), gpu))
        votes = json.loads((ROOT / f"auto-grid-scan-{gpu}.json").read_text())
        print(gpu, "scan MiB, contents, before and after us", verify_votes(votes, gpu))
    print(4090, "scan pilot, verified fills and mixed models. Parked GiB, prime, alternating, simultaneous ms",
          verify_grid(*(records(f"grid-{name}-4090") for name in ("pilot", "pair", "mixed", "pressure"))))
    print(4090, "four transfers with cutoff, dense and sparse before and after ms",
          guarded_transfers(*(records(f"cutoff-{name}-4090") for name in ("dense", "sparse", "models"))))
    print(4090, "four transfers, sparse and dense before and after ms",
          grid_transfers(records("grid-sparse-4090"), records("grid-dense-4090"),
                         json.loads((ROOT / "auto-grid-damage-4090.json").read_text())))
    print(4090, "fixed input, first-token and reply times ms", verify_solo(records("fixed-4090"), fixed=True))
    print(4090, "registration and bypass ms, different native replies",
          verify_sampling(records("sample-4090"), records("bypass-4090")))
    print(4090, "expert cache, first-token and reply times ms", verify_solo(records("solo-fit-4090")))
    print(4070, "reference render, mid-render reply, interrupted render ms", verify_render(records("render-4070")))
    print(4070, "single, four threads, launch ns", verify_dispatch(records("dispatch-4070")))
    linux = records("sparse-solo-4070")
    check_sparse_pressure(records("sparse-pressure-4070"), linux[1]["library"])
    print(4070, "sparse control, first-token and reply times ms", verify_solo(linux))
    print(4090, "dense switch ms, solo first-token and reply ms",
          sparse_controls(records("sparse-dense-4090"), records("sparse-solo-4090"), records("sparse-4090")))
    print(4090, "mixed, library, parked GiB, prime, alternating, simultaneous ms",
          verify_sparse(records("sparse-4090"), records("mixed-4090"), records("sparse-pressure-4090")))
    print(4090, "mean four turns ms", verify_transfer(records("transfer-4090")))
    for gpu in (4090, 4070):
        print(gpu, "eight pairs after growth ms", verify_recovery(records(f"recovery-{gpu}")))
        print(gpu, "mean sum of first-token and reply times ms", verify_solo(records(f"solo-{gpu}")))
        for name, times, steps in validate(*read(gpu)):
            print(gpu, name, "mean set ms", times, "median step ms", steps)
        for name, times, _ in validate(*read(gpu, warm=True), warm=True):
            print(gpu, name, "priming, alternating, simultaneous ms", times)
