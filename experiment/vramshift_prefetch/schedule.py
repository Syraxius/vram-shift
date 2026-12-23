"""Fit a one-step transfer schedule from an eager forward's CUDA events.

Rows are (stall_us, compute_us, staging_bytes) ordered by actual block call.
No model names, tensor contents, absolute times or device addresses.
"""


def compile_plan(rows, budget, hook_us=30):
    """Maximize predicted overlap minus hooks for a single copy lookahead.

    Selecting edge i prefetches group i while i-1 computes. Consecutive
    selections share a hook and can hold two staging areas simultaneously.
    The empty plan is always legal. Ties prefer fewer transfers.
    """
    if (not 1 <= len(rows) <= 4096 or type(budget) is not int or budget < 0
            or type(hook_us) is not int or hook_us < 0
            or any(len(row) != 3 or any(type(n) is not int or n < 0 for n in row)
                   for row in rows)):
        raise ValueError("Expected bounded nonnegative measurement rows")
    best = {False: (0, 0)}
    back = []
    for i in range(1, len(rows)):
        stall, _, size = rows[i]
        benefit = min(rows[i - 1][1], stall)
        parent = max(best, key=best.get)
        nxt = {False: best[parent]}
        link = {False: parent}
        if size and benefit > 0:
            for previous, (score, count) in best.items():
                if size + (rows[i - 1][2] if previous else 0) > budget:
                    continue
                candidate = (score + benefit - hook_us * (1 if previous else 2), count - 1)
                if True not in nxt or candidate > nxt[True]:
                    nxt[True] = candidate
                    link[True] = previous
        best = nxt
        back.append(link)
    state = max(best, key=best.get)
    gain = best[state][0]
    selected = []
    for i in range(len(rows) - 1, 0, -1):
        if state:
            selected.append(i)
        state = back[i - 1][state]
    return tuple(reversed(selected)), gain


class Calibration:
    def __init__(self, torch, device, groups):
        self.torch = torch
        self.stream = torch.cuda.current_stream(device)
        self.groups = groups
        self.steps = []
        self.staging = {}

    def mark(self):
        event = self.torch.cuda.Event(enable_timing=True)
        event.record(self.stream)
        return event

    def before(self, i):
        self.steps.append([i, self.mark()])

    def ready(self):
        self.steps[-1].append(self.mark())

    def done(self):
        self.steps[-1].append(self.mark())

    def finish(self):
        if ([s[0] for s in self.steps] != list(range(self.groups))
                or not 1 <= self.groups <= 4096 or any(len(s) != 4 for s in self.steps)):
            return None
        self.steps[-1][-1].synchronize()
        return [(round(start.elapsed_time(ready) * 1000), round(ready.elapsed_time(done) * 1000),
                 self.staging.get(i, 0)) for i, start, ready, done in self.steps]
