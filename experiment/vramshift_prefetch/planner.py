"""Scheduling for the isolated ComfyUI experiment. No CUDA imports."""
from contextlib import ExitStack


def cold_groups(layers, cached):
    """Read one residency snapshot per arena. Hints can suppress only speculation.

    Comfy AIMDO reports a bitmask for each 32 MiB page. The original forward
    always resolves demand faults, including any changes after the snapshot.
    """
    snapshots = {}
    cold = set()
    for index, modules in enumerate(layers):
        for m in modules:
            if m in cached:
                continue
            arena, address, size = m._v
            if size == 0:
                continue
            if not hasattr(arena, "get_residency") or not hasattr(arena, "base_addr"):
                return set()
            if arena not in snapshots:
                snapshots[arena] = arena.get_residency()
            pages = snapshots[arena]
            offset = address - arena.base_addr
            first, last = offset >> 25, (offset + size - 1) >> 25
            if offset < 0 or size < 0:
                return set()
            if not pages:
                return set()
            if last >= len(pages) or getattr(m, "_v_signature", None) is None or any(
                    pages[i] & 1 == 0 for i in range(first, last + 1)):
                cold.add(index)
                break
    return cold


class Successors:
    """Learn adjacent events online. Never train on a predictor's own output."""

    def __init__(self):
        self.edges = {}

    def record(self, source, target):
        candidate, count = self.edges.get(source, (None, 0))
        self.edges[source] = (target, min(count + 1, 2) if candidate == target else 1)

    def predict(self, source):
        target, count = self.edges.get(source, (None, 0))
        return target if count >= 2 else None


class Forward:
    """Keep one speculative acquisition. Always wait on the *actual* input."""

    def __init__(self, count, policy, history, acquire):
        if policy not in ("demand", "inspect", "learned", "hybrid", "miss-test"):
            raise ValueError("Unknown prefetch policy")
        self.count, self.policy = count, policy
        self.history, self.acquire = history, acquire
        self.previous = self.current = self.pending = None
        self.active = ExitStack()
        self.future = ExitStack()
        self.hits = self.misses = self.requests = 0

    def guess(self, index):
        if self.policy == "demand":
            return None
        if self.policy == "miss-test" and index == self.count // 2 and index + 2 < self.count:
            # Deliberately get one dependency wrong in each forward.
            return index + 2
        if self.policy in ("learned", "hybrid"):
            value = self.history.predict(index)
            if value is not None or self.policy == "learned":
                return value
            # A single contradiction turns off structural speculation here.
            if index in self.history.edges and self.history.edges[index][0] != index + 1:
                return None
        return index + 1 if index + 1 < self.count else None

    def before(self, index):
        if self.current is not None or not 0 <= index < self.count:
            raise RuntimeError("Expected non-nested block calls")
        if self.previous is not None:
            self.history.record(self.previous, index)
        if self.pending == index:
            self.active = self.future.pop_all()
            wait = self.wait
            self.pending = None
            self.hits += 1
        else:
            self.discard()
            wait = self.active.enter_context(self.acquire(index))
        self.current = index
        self.requests += 1
        wait()
        guess = self.guess(index)
        if guess is not None and guess != index and 0 <= guess < self.count:
            self.wait = self.future.enter_context(self.acquire(guess))
            self.pending = guess

    def after(self, index):
        if self.current != index:
            raise RuntimeError("Block exit did not match entry")
        self.active.close()
        self.previous, self.current = index, None

    def discard(self):
        if self.pending is not None:
            self.pending = None
            self.misses += 1
            self.future.close()

    def close(self):
        try:
            self.discard()
        finally:
            self.active.close()
