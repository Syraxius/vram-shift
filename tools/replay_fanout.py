"""Replay four-way local inference measurements with their direct controls."""
import math
import re
from statistics import mean

from tools.replay_automatic import JOIN, check_sparse_runs, records, require, verify_idle_scenarios

WORKERS = {
    4090: "60603b5220979326d4802256a13adc58c78a37b8a5ab87ebb38def358cdaaf5f",
    4070: "ac6fd741ab25105674b4374ce8cfffd6b0fe5160d7a365fd73c4ea609a5a56cc",
}
QWEN = "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"
MUSE = "ded20b3bb3e98b9872a53e6e4c59b4b2e4c77d793c9559ac5c534d415addeb91"
PROMPT_TOKENS = (196, 200, 203, 200)


def check_reply(reply, tokens):
    require(reply["prompt_tokens"] == tokens)
    require(0 < reply["ttft_ms"] <= reply["total_ms"] < math.inf)
    require(re.fullmatch("[0-9a-f]{64}", reply["digest"]))


def validate_group(burst, servers, serial, *, lengths=None, prompt_lengths=PROMPT_TOKENS, extra=0):
    require(len(burst) == 4)
    for i, reply in enumerate(burst):
        check_reply(reply, prompt_lengths[i] + extra)
        if lengths is not None:
            require(reply["generated"] == lengths[i])
        require(reply["task"] == i and reply["server"] == i % servers)
        require(math.isfinite(reply["offset"]) and reply["offset"] >= 0)
        if serial and i:
            prior = burst[i-1]
            require(reply["offset"] + .01 >= prior["total_ms"] + prior["offset"])
        if not serial:
            require(reply["offset"] < 50)


def validate(row, worker, servers, slots, serial=False, delay=400, model=QWEN, *,
             lengths=None, prompt_lengths=PROMPT_TOKENS, primed=False):
    # Early Qwen3 runs checked the file in the launcher. The later runner
    # records the model fingerprint too. Require it for the Glimmer trials.
    require(model in (QWEN, MUSE) and row.get("model_sha256", QWEN) == model)
    extra = int(model == MUSE)
    require(row["library"] == worker and row["servers"] == servers and row["slots"] == slots)
    require(row["serial"] is serial and row["delay_ms"] == delay and 0 < row["launch_ms"] < math.inf)
    require(len(row["warmups"]) == servers and len(row["history"]) == 3)
    require(len(row["batches"]) == 2)
    for reply in row["warmups"]:
        check_reply(reply, 14 + extra)
    for burst in row["batches"]:
        validate_group(burst, servers, serial, lengths=lengths, prompt_lengths=prompt_lengths, extra=extra)
    history = row["history"]
    if worker == "native":
        require(history == [[], [], []])
    elif servers == 1:
        require(history == [[["active", 1]]] * 3)
    else:
        initial = ["active", 2] if primed else ["parked", 1]
        require(history[0] == [initial, ["active", 1]])
        for before, after in zip(history, history[1:]):
            require(len(after) == servers and any(stage == "active" for stage, _ in after))
            for (_, a), (stage, b) in zip(before, after):
                require(stage in ("active", "parked") and type(b) is int and b >= a)


def hashes(row):
    return [reply["digest"] for reply in row["warmups"]] + [
        reply["digest"] for burst in row["batches"] for reply in burst]


def finish(burst):
    # All four clocks start at one barrier. Never add overlapping latencies.
    return max(reply["offset"] + reply["total_ms"] for reply in burst)


def report(rows):
    waves = [burst for row in rows for burst in row["batches"]]
    first = mean(min(r["offset"] + r["ttft_ms"] for r in b) for b in waves)
    last = mean(finish(b) for b in waves)
    full = mean(r["launch_ms"] + r["delay_ms"] + sum(map(finish, r["batches"])) for r in rows)
    return tuple(round(v, 2) for v in (first, last, full))


def paired(rows, gpu, slots=2):
    old, new = JOIN[gpu], WORKERS[gpu]
    order = ("native", old, new, new, old, "native")
    require(len(rows) == len(order))
    for row, worker in zip(rows, order):
        validate(row, worker, 2, slots)
        require(hashes(row) == hashes(rows[0]))
        if worker == new:
            require(row["history"][1:] == [[["active", 2], ["active", 1]]] * 2)
        elif worker == old:
            require(sum(turns for _, turns in row["history"][-1]) > 3)
    return [report([row for row in rows if row["library"] == w]) for w in order[:3]]


def guards(rows, gpu, workers=WORKERS):
    worker = workers[gpu]
    verify_idle_scenarios(rows[:-1], worker, joined=True)
    r = rows[-1]
    require(r["scenario"] == "scratch" and r["library"] == worker and r["sparse"] is True)
    require(r["warm"] == r["filled"] == [2, 1] and r["mib"] == 101)
    require(r["requests_per_client"] == 17 and r["scratch_mib"] == 4)
    require(r["verified_bytes"] == 202 * 2**20 and len(r["turns"]) == 2)
    require(all(0 < b - a <= 2 for a, b in zip(r["filled"], r["turns"])))


def same_server(rows, gpu, queued=False, model=QWEN):
    """One shared server. Compare outputs only at the same batching shape."""
    require(len(rows) == 8)
    for i, row in enumerate(rows):
        first = i % 2 == 0
        worker = "native" if i < 2 or i >= 6 else WORKERS[gpu]
        validate(row, worker, 1, 1 if queued and first else 4,
                 serial=first and not queued, model=model)
        require(row["warmups"][0]["digest"] == rows[0]["warmups"][0]["digest"])
    results = []
    for i in range(2):
        a, b, c, d = rows[i::2]
        refs = list(zip(hashes(a)[1:], hashes(d)[1:]))
        varied = sum(x != y for x, y in refs)
        matches = sum(digest in reference for run in (b, c)
                      for digest, reference in zip(hashes(run)[1:], refs))
        results.append((report([a, d]), report([b, c]), varied, matches))
    return results


def immediate(rows, gpu):
    require(len(rows) == 3)
    for row, worker in zip(rows, ("native", JOIN[gpu], WORKERS[gpu])):
        validate(row, worker, 2, 2, delay=0)
        require(hashes(row) == hashes(rows[0]))
    return [report([row]) for row in rows]


LOCAL_SERVERS = {
    4090: "878a29c04350baa0b5df0d6908173527c234df1002ee368098e1a8497ff10081",
    4070: "8cb18467ba6cbe84a3f7eb41887b7cba552980a658b42c009b0a11989dce1c79",
}


def shared_pool(initial, repeats, serial, gpu):
    """One constant KV budget. Report reference variation instead of assuming determinism."""
    worker = WORKERS[gpu]
    capacity = 131072 if gpu == 4090 else 16384
    require(len(initial) == len(repeats) == 4 and len(serial) == 2)
    controls = (
        (initial, False, (4, 1, 1, 4), ("native", "native", worker, worker)),
        (repeats, False, (4, 4, 4, 4), ("native", worker, worker, "native")),
        (serial, True, (4, 4), ("native", worker)),
    )
    for group, mode, widths, launches in controls:
        for row, slots, library in zip(group, widths, launches):
            validate(row, library, 1, slots, mode, model=MUSE if gpu == 4090 else QWEN)
            require(row["server_sha256"] == LOCAL_SERVERS[gpu])
            require(row["context_pool"] == row["slot_context"] == capacity)
            require(row["shared_kv"] is (slots == 4))
            require(row["projector"] is (gpu == 4090) and row["adapter"] is (gpu == 4090))
            require(hashes(row)[0] == hashes(initial[0])[0])
    # Serial controls check the same model, shared KV and all four slots.
    require(hashes(initial[1]) == hashes(initial[2]) and hashes(serial[0]) == hashes(serial[1]))
    direct = [initial[0], repeats[0], repeats[3]]
    managed = [initial[3], repeats[1], repeats[2]]
    refs = list(zip(*(hashes(r)[1:] for r in direct)))
    unstable = sum(len(set(values)) > 1 for values in refs)
    hits = sum(value in reference for row in managed
               for value, reference in zip(hashes(row)[1:], refs))
    times = [report(group) for group in ([initial[1]], direct, [initial[2]], managed,
                                         [serial[0]], [serial[1]])]
    return times, unstable, hits


def pressure_checks(gpu):
    models = records(f"fanout-alternating-{gpu}")
    pressure = records(f"fanout-pressure-{gpu}")
    require(len(models) == len(pressure) == 1)
    require(models[0]["library"] == WORKERS[gpu])
    native = records(f"join-models-{gpu}")[0]
    check_sparse_runs([native, *models], False, {}, [(2, 1)], linux=gpu == 4070)
    verify_pressure(pressure, gpu, WORKERS[gpu])


def verify_pressure(pressure, gpu, worker):
    require(len(pressure) == 1 and pressure[0]["library"] == worker)
    if gpu == 4090:
        require(pressure[0]["final"] == [6, 5])
        check_sparse_runs([records("join-pressure-4090")[0], *pressure], True, {})
    else:
        row = pressure[0]
        require(row["scenario"] is None and row["mib"] == 4352 and row["turns"] == [4, 4])
        require(row["verified_bytes"] == 8704 * 2**20 and not row.get("sparse"))
        require(len(row["step_ms"]) == 4 and all(0 < ms < math.inf for ms in row["step_ms"]))


if __name__ == "__main__":
    print("Times in ms · mean first token, last reply, startup through both bursts (including delay)")
    for device in WORKERS:
        guards(records(f"fanout-guard-{device}"), device)
        print(device, "two servers, two slots each · direct, previous, updated",
              paired(records(f"fanout-paired-{device}"), device))
        print(device, "two servers, one slot each", paired(records(f"fanout-single-{device}"), device, 1))
        print(device, "immediate requests", immediate(records(f"fanout-immediate-{device}"), device))
        print(device, "one server, serial then parallel · direct, updated, native variations, matches /16",
              same_server(records(f"fanout-shared-{device}"), device))
        pressure_checks(device)
        print(device, "fixed pool · queued and concurrent direct, then managed, serial controls, "
              "native variations, matches /24",
              shared_pool(records(f"fanout-pool-{device}"),
                          records(f"fanout-pool-variance-{device}"),
                          records(f"fanout-pool-serial-{device}"), device))
        print(device, "Qwen, one then four slots",
              same_server(records(f"fanout-queue-{device}"), device, True))
    print("4090 Muse, one then four slots",
          same_server(records("fanout-glimmer-4090"), 4090, True, MUSE))
