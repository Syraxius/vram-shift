"""Exercise ordering and early cancellation without a ComfyUI installation."""
from contextlib import contextmanager
import unittest

from integrations.comfyui_vramshift.pipeline import Pipeline, prepare_cache


class FakeTensor:
    dtype = "bf16"
    device = 0

    def __init__(self, raw, count=1):
        self.raw = raw
        self.count = count

    def clone(self):
        import copy
        return copy.copy(self)

    def element_size(self):
        return 2

    def numel(self):
        return self.count

    def is_contiguous(self):
        return True

    def view(self, dtype):
        assert dtype == "u8"
        return self


class CacheTest(unittest.TestCase):
    bfloat16, uint8 = "bf16", "u8"

    def equal(self, a, b):
        return a.raw == b.raw and a.count == b.count

    def test_identical_bytes_reuse_across_different_objects(self):
        cache = {}
        text = FakeTensor(b"\0\0")
        self.assertTrue(prepare_cache(cache, text, 40, self))
        self.assertIsNot(cache["key"], text)
        cache[0, "k"] = 42
        self.assertTrue(prepare_cache(cache, text.clone(), 40, self))
        self.assertEqual(cache[0, "k"], 42)
        # A numeric comparison would treat +0 and -0 as equal.
        text.raw = b"\0\x80"
        self.assertTrue(prepare_cache(cache, text, 40, self))
        self.assertNotIn((0, "k"), cache)
        cache[0, "v"] = 23
        text.device = 1
        self.assertTrue(prepare_cache(cache, text, 40, self))
        self.assertNotIn((0, "v"), cache)

    def test_ineligible_text_invalidates_every_layer(self):
        cache = {(1, "v"): 1, (39, "k"): 2}
        text = FakeTensor(b"", count=(1 << 30) // (2 * 81) + 1)
        self.assertFalse(prepare_cache(cache, text, 40, self))
        self.assertFalse(cache)
        text.count -= 1
        self.assertTrue(prepare_cache(cache, text, 40, self))
        text.dtype = "f32"
        self.assertFalse(prepare_cache(cache, text, 40, self))
        self.assertFalse(cache)
        self.assertFalse(prepare_cache(None, text, 40, self))


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.pins = set()
        self.ready = set()
        self.fail_at = None
        self.trace = []
        self.pipe = Pipeline(4, self.acquire)
        self.addCleanup(self.pipe.close)

    @contextmanager
    def acquire(self, i):
        self.assertNotIn(i, self.pins)
        self.pins.add(i)
        self.trace.append(("pin", i))
        try:
            self.assertLessEqual(len(self.pins), 2)
            if self.fail_at == i:
                raise ValueError("partial transfer")
            yield lambda: self.ready.add(i)
        finally:
            self.pins.remove(i)
            self.ready.discard(i)
            self.trace.append(("release", i))

    def compute(self, i):
        self.assertEqual(self.ready, {i})
        self.assertEqual(self.pins, {i, i + 1} if i < 3 else {3})
        self.trace.append(("run", i))
        return i + 1

    def test_wait_then_overlap_exactly_one(self):
        for i in range(4):
            self.assertEqual(self.pipe.run(i, lambda: self.compute(i)), i + 1)
        self.assertFalse(self.pins)
        self.assertEqual([i for action, i in self.trace if action == "release"], list(range(4)))
        with self.assertRaises(RuntimeError):
            self.pipe.run(4, self.fail)

    def test_cancel_between_blocks(self):
        self.pipe.run(0, lambda: self.compute(0))
        self.assertEqual(self.pins, {1})
        self.pipe.close()
        self.assertFalse(self.pins)

    def test_cancel_during_compute(self):
        with self.assertRaises(KeyboardInterrupt):
            self.pipe.run(0, lambda: self.interrupt())
        self.pipe.close()
        self.assertFalse(self.pins)

    def interrupt(self):
        raise KeyboardInterrupt

    def test_partial_transfer_releases_both(self):
        self.fail_at = 1
        with self.assertRaisesRegex(ValueError, "partial"):
            self.pipe.run(0, self.fail)
        self.assertFalse(self.pins)

    def test_out_of_order_never_consumes_wrong_block(self):
        with self.assertRaises(RuntimeError):
            self.pipe.run(1, self.fail)
        self.assertEqual(self.trace, [])
        self.pipe.run(0, lambda: self.compute(0))
        with self.assertRaises(RuntimeError):
            self.pipe.run(0, self.fail)
        self.pipe.close()
        self.assertFalse(self.pins)
