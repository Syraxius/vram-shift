"""Offline accounting for the opt-in Windows CUDA volume profiler."""

DIRECTIONS = ("h2d", "d2h", "d2d", "unspecified")


def copy_intervals(lines, requests):
    """Return API call and byte deltas between consecutive idle status samples."""
    samples = []
    for line in lines:
        if not line.startswith("VRAMSHIFT_VOLUME "):
            continue
        counters = [int(n) for n in line.split()[1:]]
        if len(counters) != 2 * len(DIRECTIONS) or min(counters) < 0:
            raise ValueError("Invalid CUDA volume counters")
        samples.append(counters)
    if not samples:
        return None
    if len(samples) != requests + 1:
        raise ValueError("Expected a warmup sample and one status per request")
    intervals = []
    for start, end in zip(samples, samples[1:]):
        delta = [b - a for a, b in zip(start, end)]
        if min(delta) < 0:
            raise ValueError("Non-monotone CUDA counts")
        intervals.append({key: delta[i*2:i*2+2] for i, key in enumerate(DIRECTIONS)})
    return intervals
