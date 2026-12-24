"""Validate the no-delay CUDA pairing test against two direct runs per system."""
from statistics import mean

from tools.replay_automatic import records, require, verify_render
from tools.replay_fanout import (LOCAL_SERVERS, QWEN, WORKERS, finish, guards, hashes,
                                 report, validate, verify_pressure)


ACTIVE = {
    4090: "49f13145ddbd6d234c37f6479311306affde0ba87a520a70d9f1baed4fb1583d",
    4070: "c56d68d4d07a09ac8aaf696971a3f86728cebc702079e530370c9fb2614df5e1",
}


def profile(row, gpu, worker, slots, serial=False, delay=0):
    validate(row, worker, 1 if serial else 2, slots, serial, delay)
    require(row["server_sha256"] == LOCAL_SERVERS[gpu] and row["model_sha256"] == QWEN)
    require(row["slot_context"] == 2048 and row["context_pool"] == 2048 * slots)
    require(all(row[key] is False for key in ("adapter", "projector", "shared_kv")))
    if worker == ACTIVE[gpu] and not serial:
        require(row["history"][1:] == [[["active", 2], ["active", 1]]] * 2)


def summary(pair):
    # The barrier is common. A first token, first completed answer and
    # completion of all four assignments measure different user experiences.
    first_token, elapsed, full = report(pair)
    first_done = mean(min(r["offset"] + r["total_ms"] for r in b)
                      for row in pair for b in row["batches"])
    waves = [round(mean(finish(row["batches"][i]) for row in pair), 2) for i in range(2)]
    return first_token, round(first_done, 2), *waves, elapsed, full


def compare(rows, gpu, slots=2, serial=False):
    order = ["native", WORKERS[gpu], ACTIVE[gpu]]
    require(len(rows) == 6)
    for row, worker in zip(rows, order + order[::-1]):
        profile(row, gpu, worker, slots, serial, 400 if serial else 0)
    n = len(rows[0]["warmups"])
    require(len({v for row in rows for v in hashes(row)[:n]}) == 1)
    # A request is compared with the same task in the same wave. Preserve
    # differences between the native sessions, even if only one is seen again.
    references = list(zip(hashes(rows[0])[n:], hashes(rows[-1])[n:]))
    varied = sum(a != b for a, b in references)
    for row in rows[1:-1]:
        require(all(v in ref for v, ref in zip(hashes(row)[n:], references)))
    return varied, [summary([rows[i], rows[-1-i]]) for i in range(3)]


def validate_controls(gpu):
    guards(records(f"arrival-guard-{gpu}"), gpu, ACTIVE)
    verify_pressure(records(f"arrival-pressure-{gpu}"), gpu, ACTIVE[gpu])
    rested = records(f"arrival-rested-{gpu}")
    require(len(rested) == 1)
    profile(rested[0], gpu, ACTIVE[gpu], 2, delay=400)
    controls = records(f"fanout-paired-{gpu}")
    for i in (0, -1):
        validate(controls[i], "native", 2, 2)
    return sum(v in ref for v, ref in zip(hashes(rested[0])[2:],
               zip(hashes(controls[0])[2:], hashes(controls[-1])[2:])))


def interrupted(rows):
    times = verify_render(rows)
    require([r["library"] for r in rows[:2]] == [ACTIVE[4070], WORKERS[4070]])
    reference = records("render-4070")[0]
    require(rows[0]["replies"][0]["digest"] == reference["replies"][0]["digest"])
    require(rows[0]["renders"][0]["rgb"] == reference["renders"][0]["rgb"])
    return times


if __name__ == "__main__":
    print("4070 interrupted video · reference, mid-render reply, interrupted render ms",
          interrupted(records("arrival-render-4070")))
    print("Times in ms for direct, previous and updated. Each row lists first token, first "
          "answer, first wave, second wave, mean wave and startup through both waves.")
    for device in ACTIVE:
        for name, width in (("live", 2), ("queue", 1), ("single", 4)):
            changes, groups = compare(records(f"arrival-{name}-{device}"), device, width, name == "single")
            print(device, name, "native differences /8", changes)
            for group in groups:
                print(*group)
        print(device, "rested matches against earlier direct runs /8", validate_controls(device))
