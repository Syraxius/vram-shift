"""Compile byte ranges from one immutable input into equal-size cache pages.

A research tool for trusted local traces. Offsets rank pages. They never
authorize reuse across requests, lifetimes or processes.
"""
from collections import Counter

PAGE = 1 << 20


def spans(offset, size, width=PAGE):
    """Yield (page index, offset within page, byte count) in request order."""
    if offset < 0 or size <= 0 or width <= 0:
        raise ValueError("Expected a nonnegative offset and positive sizes")
    while size:
        page, start = divmod(offset, width)
        count = min(width - start, size)
        yield page, start, count
        offset += count
        size -= count


def compile_pages(trace, length, budget, width=PAGE):
    if length < 1 or budget < 0 or width < 1:
        raise ValueError("Invalid input length, cache budget or page width")
    weights = Counter()
    for offset, size in trace:
        if offset + size > length:
            raise ValueError("Range crosses the end of the input")
        for page, _, count in spans(offset, size, width):
            if page < length // width:
                weights[page] += count
    # Counter preserves first appearance for ties. Packing in address order
    # lets consecutive hot pages share one copy in the split-copy control.
    return sorted(p for p, _ in weights.most_common(budget // width))


def coverage(trace, selected, width=PAGE):
    pages = set(selected)
    total = covered = whole = requests = runs = 0
    for offset, size in trace:
        requests += 1
        total += size
        complete = True
        prior = None
        for page, _, count in spans(offset, size, width):
            present = page in pages
            if present != prior:
                runs += 1
                prior = present
            if present:
                covered += count
            else:
                complete = False
        if complete:
            whole += size
    return dict(requests=requests, runs=runs, requested_bytes=total,
                covered_bytes=covered, whole_request_bytes=whole)


def compile_runs(trace, length, budget, extra_copy_cost, width=PAGE):
    """Price transitions in equivalent bytes. Return a feasible plan and
    a certificate bounding how far it can be from the best training score.

    For a fixed per-page price, two states per page suffice. The next page
    either keeps the current source or pays for the requests it divides.
    A partial final page is forced to remain in host memory.
    """
    if min(length, width) < 1 or min(budget, extra_copy_cost) < 0:
        raise ValueError("Invalid budget or dimensions")
    pages = length // width
    limit = min(pages, budget // width)
    weights = [0] * (pages + 1)
    crossing = [0] * (pages + 1)
    for start, size in trace:
        if start + size > length:
            raise ValueError("Invalid range")
        for i, off, n in spans(start, size, width):
            weights[i] += n
            if not off and i*width > start:
                crossing[i] += extra_copy_cost

    def solve(price):
        # Both imaginary predecessors cost zero at the left edge.
        cold = hot = 0
        back = bytearray(pages)
        for i in range(pages):
            cost = crossing[i]
            cold_from_hot = hot - cost > cold
            hot_from_hot = hot >= cold - cost
            back[i] = cold_from_hot + 2*hot_from_hot
            cold, hot = (hot - cost if cold_from_hot else cold,
                         (hot if hot_from_hot else cold - cost) + weights[i] - price)
        # An interior request crossing into the tail incurs one more split.
        active = hot - crossing[pages] > cold
        best = hot - crossing[pages] if active else cold
        selected = []
        for i in reversed(range(pages)):
            if active:
                selected.append(i)
            active = (back[i] >> active) & 1
        return list(reversed(selected)), best

    low, high = 0, max(weights) + 1
    plan, value, bound = [], 0, sum(weights)
    while low <= high:
        price = (low + high) // 2
        chosen, net = solve(price)
        bound = min(bound, net + price * limit)
        if len(chosen) > limit:
            low = price + 1
        else:
            score = net + price * len(chosen)
            if score > value:
                plan, value = chosen, score
            high = price - 1
    return plan, value, bound
