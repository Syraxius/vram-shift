"""Replay time-window trials. Keep control variance and changed replies visible."""
from statistics import mean

from tools.replay_arrival import ACTIVE, summary
from tools.replay_automatic import records, require
from tools.replay_fanout import (LOCAL_SERVERS, PROMPT_TOKENS, QWEN, check_reply,
                                 finish, hashes, validate)

PACED = {
    4090: "0259758336a6a2b699492ac4709a0cd42a2c61ec566ce68963b3d5104db66727",
    4070: "0b86a204cb3a334018ca92b5a4acea557954baa8cdb56037979e01c1c0e9e50a",
}
CROSS = {
    4090: "ef493f1a7d9d7f360fc412f8084d929b5641d6313d8b1f30983df0a9431c44e4",
    4070: "cbc3b93909f5c800e663e2627a8d99ba89524bd123074900ce36ebe2b6457188",
}
SKEW = (64, 256, 96, 160)
LONG = (726, 730, 733, 730)
BOTH = [["active", 2], ["active", 1]]
WARM = [["parked", 1], ["active", 1]]


def controls(row, gpu, worker, slots, uneven, crossover=False):
    require(row["model_sha256"] == QWEN and row["server_sha256"] == LOCAL_SERVERS[gpu])
    require(row["slot_context"] == 2048 and row["context_pool"] == slots * 2048)
    require(all(row[k] is False for k in ("adapter", "projector", "shared_kv")))
    if crossover:
        require(len(row["batches"]) == 8)
        require(row["history"] == ([[]] if worker == "native" else [BOTH]) * 9)
        require(len(row["prime"]) == 2)
        for reply in row["prime"]:
            check_reply(reply, 8)
        require(row["prime"][0]["digest"] == row["prime"][1]["digest"])
    elif worker != "native":
        require(row["history"] == [WARM, BOTH, BOTH])
    # Reuse per-task validation in two-wave chunks. The crossover has
    # separate residency checks because it starts with a primed pair.
    if not crossover:
        require("order" not in row and "waits" not in row)
    for i in range(0, 8 if crossover else 2, 2):
        pair = (dict(row, batches=row["batches"][i:i+2], history=row["history"][i:i+3])
                if crossover else row)
        # The last pair has one additional token in its generated queue log.
        lengths = tuple(n + (i == 6) for n in LONG) if uneven else PROMPT_TOKENS
        validate(pair, worker, 2, slots, delay=400 if crossover else 0,
                 lengths=SKEW if uneven else None, prompt_lengths=lengths, primed=crossover)
        if not uneven:
            require(all("generated" not in r for b in pair["batches"] for r in b))


def fresh(rows, gpu, slots, uneven=False):
    require(len(rows) == 6)
    order = ["native", ACTIVE[gpu], PACED[gpu]]
    for row, worker in zip(rows, order + order[::-1]):
        controls(row, gpu, worker, slots, uneven)
    require(len({v for row in rows for v in hashes(row)[:2]}) == 1)
    refs = list(zip(hashes(rows[0])[2:], hashes(rows[-1])[2:]))
    times, changed = [], []
    for i in range(3):
        group = [rows[i], rows[-1-i]]
        times.append(summary(group))
        changed.append(sum(value not in ref for row in group for value, ref in zip(hashes(row)[2:], refs)))
    if slots == 1:
        require(hashes(rows[0]) == hashes(rows[-1]) and not any(changed))
    return times, sum(x != y for x, y in refs), changed


def paired(rows, gpu, slots, uneven=False, direct=False):
    require(len(rows) == 2)
    arms = {"A": [], "B": []}
    differences = 0
    requests = []
    for row, order in zip(rows, ("ABBABAAB", "BAABABBA")):
        controls(row, gpu, "native" if direct else CROSS[gpu], slots, uneven, crossover=True)
        require(row["order"] == order and len(row["waits"]) == len(order))
        for arm, burst, waits in zip(order, row["batches"], row["waits"]):
            require(len(waits) == (0 if direct else 2))
            for worker in waits:
                require(isinstance(worker, list))
                require(arm == "B" or not worker)
                require(all(type(value) is int and 1 <= value <= 64 for value in worker))
                # total_wait, allowing an early final wake and clock granularity
                require(2 * sum(worker) <= finish(burst) + 2 * 64 + 2 * 16)
                requests.extend(worker)
            arms[arm].append(burst)
        for left, right in zip(row["batches"][::2], row["batches"][1::2]):
            differences += sum(a["digest"] != b["digest"] for a, b in zip(left, right))
    require(len({v for r in rows for v in hashes(r)[:2]}) == 1)
    require(rows[0]["prime"][0]["digest"] == rows[1]["prime"][0]["digest"])
    if slots == 1:
        require(not differences and hashes(rows[0]) == hashes(rows[1]))
    if not direct:
        require(len(requests) > 0)
    base = [finish(b) for b in arms["A"]]
    test = [finish(b) for b in arms["B"]]
    return (round(mean(base), 2), round(mean(test), 2), sum(b < a for a, b in zip(base, test)),
            differences, len(requests))


if __name__ == "__main__":
    print("Direct repeat on Windows", paired(records("graph-direct-4090"), 4090, 2, direct=True))
    print("Additional Linux one-slot run", [r[4] for r in fresh(records("graph-repeat-4070"), 4070, 1)[0]])
    for device in PACED:
        grid = records(f"graph-fresh-{device}")
        require(len(grid) == 18)
        for i, (size, skew) in enumerate(((2, False), (1, False), (1, True))):
            report, varied, changed = fresh(grid[i*6:i*6+6], device, size, skew)
            print(device, size, "uneven" if skew else "equal",
                  "mean ms direct, standard, paced", [r[4] for r in report],
                  "native variation", varied, "outside direct references", changed)
            crossover = records(f"graph-crossover-{device}")
            require(len(crossover) == 6)
            print("same processes, A/B ms, B wins /8, differences /32, wait requests",
                  paired(crossover[i*2:i*2+2], device, size, skew))
