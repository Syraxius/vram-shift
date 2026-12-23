"""A single forward owns at most the current block and its immediate successor."""
from contextlib import ExitStack


def prepare_cache(cache, text, count, torch):
    """Bind every cached block to a single, exact copy of the conditioning."""
    if cache is None:
        return False
    if (text.dtype != torch.bfloat16 or not text.is_contiguous()
            or text.numel() * text.element_size() * (2 * count + 1) > 1 << 30):
        cache.clear()
        return False
    key = text.view(torch.uint8)
    old = cache.get("key")
    if old is None or old.device != key.device or not torch.equal(old, key):
        cache.clear()
        cache["key"] = key.clone()
    return True


class Pipeline:
    def __init__(self, count, acquire):
        self.count = count
        self.acquire = acquire
        self.index = 0
        self.reuse = False
        self.text = None
        self.pending = ExitStack()
        self.wait = None

    def close(self):
        self.pending.close()

    def stage(self, index):
        self.wait = self.pending.enter_context(self.acquire(index))

    def run(self, index, compute):
        if index != self.index or index >= self.count:
            raise RuntimeError("Unexpected Wan block order")
        if self.wait is None:
            self.stage(index)
        with self.pending.pop_all():
            self.wait()
            self.index += 1
            if self.index < self.count:
                self.stage(self.index)
            return compute()
