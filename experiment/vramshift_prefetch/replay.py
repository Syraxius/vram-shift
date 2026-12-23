"""Score the next observed source and byte count, never buffer contents.

Read one private profiling-worker log at a time. No addresses, paths, model
names or source IDs are included in the aggregate output.
"""
import argparse
from collections import Counter
import json
import re
from os import fstat


def tensor_sizes(file):
    """Read the Safetensors header only. Size ties cannot identify a weight."""
    size = fstat(file.fileno()).st_size
    header = int.from_bytes(file.read(8), "little")
    if not 2 <= header <= min(16 << 20, size - 8):
        raise ValueError("Invalid or oversized Safetensors header")
    table = json.loads(file.read(header))
    sizes = Counter()
    for key, item in table.items():
        if key == "__metadata__":
            continue
        begin, end = item["data_offsets"]
        if type(begin) != int or type(end) != int or not 0 <= begin <= end <= size - 8 - header:
            raise ValueError("Invalid tensor byte range")
        sizes[end - begin] += 1
    return sizes

from .planner import Successors


def copies(lines):
    for line in lines:
        if b"vrs-copy truncated" in line:
            raise ValueError("Incomplete trace")
        for kind, source, size in re.findall(rb"vrs-copy ([HU]) (\d+) (\d+)", line):
            if kind == b"H":  # Generic UVA copies have ambiguous direction.
                yield int(source), int(size)


def score(events, sizes=None):
    history = Successors()
    seen = set()
    pairs = Counter()
    total = hits = asked = correct_bytes = offered = volume = 0
    last = None
    for event in events:
        source, size = event
        # Predict from prior observations only. A source ID is just an
        # address token. A perfect score can describe a rotating scratch pool.
        if last is not None:
            guess = history.predict(last)
            if guess is not None:
                asked += 1
                offered += guess[1]
                if event == guess:
                    hits += 1
                    correct_bytes += size
            history.record(last, event)
        seen.add(source)
        pairs[event] += 1
        total += 1
        volume += size
        last = event
    if total < 2:
        raise ValueError("At least two explicit host uploads are required")
    result = dict(uploads=total, source_ids=len(seen), distinct_pairs=len(pairs),
                top_four_pairs=sum(n for _, n in pairs.most_common(4)),
                transitions=total - 1, predictions=asked, matches=hits,
                bytes_uploaded=volume, predicted_bytes=offered, matched_bytes=correct_bytes)
    if sizes is not None:
        result.update(tensors=sum(sizes.values()),
                      one_size_candidate=sum(n for (_, size), n in pairs.items() if sizes[size] == 1),
                      multiple_size_candidates=sum(n for (_, size), n in pairs.items() if sizes[size] > 1))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=argparse.FileType("rb"))
    parser.add_argument("--safetensors", type=argparse.FileType("rb"))
    args = parser.parse_args()
    histogram = None
    if args.safetensors:
        with args.safetensors:
            histogram = tensor_sizes(args.safetensors)
    with args.log:
        print(json.dumps(score(copies(args.log), histogram), indent=2))
