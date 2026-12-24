"""Replay four-way local inference measurements with their direct controls."""
import math
import re
from statistics import mean

from tools.replay_automatic import JOIN, records, require, verify_idle_scenarios

WORKERS = {
    4090: "60603b5220979326d4802256a13adc58c78a37b8a5ab87ebb38def358cdaaf5f",
    4070: "ac6fd741ab25105674b4374ce8cfffd6b0fe5160d7a365fd73c4ea609a5a56cc",
}
PROMPT_TOKENS = (196, 200, 203, 200)


def check_reply(reply, tokens):
    require(reply["prompt_tokens"] == tokens)
    require(0 < reply["ttft_ms"] <= reply["total_ms"] < math.inf)
    require(re.fullmatch("[0-9a-f]{64}", reply["digest"]))


def validate(row, worker, servers, slots, serial=False, delay=400):
    require(row["library"] == worker and row["servers"] == servers and row["slots"] == slots)
    require(row["serial"] is serial and row["delay_ms"] == delay and 0 < row["launch_ms"] < math.inf)
    require(len(row["warmups"]) == servers and len(row["history"]) == 3)
    require(len(row["batches"]) == 2)
    for reply in row["warmups"]:
        check_reply(reply, 14)
    for burst in row["batches"]:
        require(len(burst) == 4)
        for i, reply in enumerate(burst):
            check_reply(reply, PROMPT_TOKENS[i])
            require(reply["task"] == i and reply["server"] == i % servers)
            require(math.isfinite(reply["offset"]) and reply["offset"] >= 0)
            if serial and i:
                prior = burst[i-1]
                require(reply["offset"] + .01 >= prior["total_ms"] + prior["offset"])
            if not serial:
                require(reply["offset"] < 50)
    history = row["history"]
    if worker == "native":
        require(history == [[], [], []])
    elif servers == 1:
        require(history == [[["active", 1]]] * 3)
    else:
        require(history[0] == [["parked", 1], ["active", 1]])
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


def guards(rows, gpu):
    worker = WORKERS[gpu]
    verify_idle_scenarios(rows[:-1], worker, joined=True)
    r = rows[-1]
    require(r["scenario"] == "scratch" and r["library"] == worker and r["sparse"] is True)
    require(r["warm"] == r["filled"] == [2, 1] and r["mib"] == 101)
    require(r["requests_per_client"] == 17 and r["scratch_mib"] == 4)
    require(r["verified_bytes"] == 202 * 2**20 and len(r["turns"]) == 2)
    require(all(0 < b - a <= 2 for a, b in zip(r["filled"], r["turns"])))


if __name__ == "__main__":
    print("Times in ms · mean first token, last reply, startup through both bursts (including delay)")
    for device in WORKERS:
        guards(records(f"fanout-guard-{device}"), device)
        print(device, "two servers, two slots each · direct, previous, updated",
              paired(records(f"fanout-paired-{device}"), device))
