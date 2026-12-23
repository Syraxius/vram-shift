"""Compare predictions with actual execution. No model files or GPU needed."""
import itertools
import json
import tempfile
import unittest
from contextlib import contextmanager

from experiment.vramshift_prefetch import inspect_stack
from experiment.vramshift_prefetch.planner import Forward, Successors
from experiment.vramshift_prefetch.replay import copies, score, tensor_sizes
from tools.replay_prefetch import ARCHIVE, paired


class FakeModule:
    def __init__(self, *children, weight=False):
        self.parts = children
        if weight:
            self._v = object()

    def children(self):
        return self.parts

    def modules(self):
        yield self
        for m in self.parts:
            yield from m.modules()


class Stack(FakeModule):
    def __iter__(self):
        return iter(self.parts)

    def __len__(self):
        return len(self.parts)


class Torch:
    class nn:
        ModuleList = Stack


class PredictionTest(unittest.TestCase):
    def test_recorded_outputs_and_reversed_order(self):
        data = json.loads(ARCHIVE.read_bytes())
        for workload, count in (("short", 8), ("long", 3)):
            result = paired(data, workload)
            self.assertEqual(len(result["baseline"]["trials"]), count)
            for p in result["candidates"]:
                self.assertEqual([t["case"] for t in p["trials"]],
                                 [t["case"] for t in result["baseline"]["trials"]])
        data["reverse"]["profiles"]["child-inspect"]["digest_sequence_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            paired(data, "short")

    def test_stack_discovery_uses_topology(self):
        blocks = [FakeModule(FakeModule(weight=True), FakeModule(weight=True)) for _ in range(4)]
        net = FakeModule(Stack(*blocks))
        group, layers = inspect_stack(net, Torch)
        self.assertEqual(list(group), blocks)
        self.assertEqual([len(row) for row in layers], [2] * 4)
        children, weights = inspect_stack(net, Torch, children=True)
        self.assertEqual(children, list(itertools.chain(*layers)))
        self.assertTrue(all(len(row) == 1 for row in weights))
        with self.assertRaises(ValueError):
            inspect_stack(FakeModule(net, net), Torch)
        blocks[3].parts = blocks[0].parts
        with self.assertRaises(ValueError):
            inspect_stack(net, Torch)

    def test_history_distrusts_a_changed_successor(self):
        h = Successors()
        for observed, expected in [(2, None), (2, 2), (3, None), (3, 3), (3, 3)]:
            h.record(1, observed)
            self.assertEqual(h.predict(1), expected)
        self.assertIsNone(h.predict(2))

    def exercise(self, mode, order, history, fail=None):
        held, waited = set(), []

        @contextmanager
        def acquire(i):
            self.assertNotIn(i, held)
            held.add(i)
            self.assertLessEqual(len(held), 2)
            try:
                def wait():
                    self.assertIn(i, held)
                    if fail == i:
                        raise RuntimeError("wait failure")
                    waited.append(i)
                yield wait
            finally:
                held.remove(i)

        plan = Forward(3, mode, history, acquire)
        try:
            for i in order:
                plan.before(i)
                self.assertEqual(waited[-1], i)
                self.assertIn(i, held)
                plan.after(i)
        finally:
            plan.close()
            self.assertFalse(held)
        self.assertEqual(waited, list(order))
        return plan

    def test_all_short_orders_branches_repeats_and_skips(self):
        for mode in ("demand", "inspect", "learned", "hybrid"):
            history = Successors()
            for order in itertools.product(range(3), repeat=5):
                self.exercise(mode, order, history)

    def test_learning_and_failed_wait(self):
        history = Successors()
        for expected in (0, 0, 2):
            plan = self.exercise("learned", [0, 1, 2], history)
            self.assertEqual((plan.hits, plan.misses), (expected, 0))
        self.assertEqual(self.exercise("learned", [0, 2], history).misses, 1)
        with self.assertRaisesRegex(RuntimeError, "wait failure"):
            self.exercise("inspect", [0, 1, 2], history, fail=1)

    def test_cancel_during_compute_releases_both_slots(self):
        held = set()

        @contextmanager
        def acquire(i):
            held.add(i)
            try:
                yield lambda: None
            finally:
                held.remove(i)

        plan = Forward(3, "inspect", Successors(), acquire)
        plan.before(0)
        self.assertEqual(held, {0, 1})
        plan.close()
        self.assertFalse(held)

    def test_header_range_and_ambiguous_sizes(self):
        header = b'{"a":{"data_offsets":[0,5]},"b":{"data_offsets":[5,10]}}'
        with tempfile.TemporaryFile() as f:
            f.write(len(header).to_bytes(8, "little") + header + b"0123456789")
            f.seek(0)
            sizes = tensor_sizes(f)
            self.assertEqual(sizes[5], 2)
            stats = score([(0, 5), (1, 5), (2, 7)], sizes)
            self.assertEqual(stats["multiple_size_candidates"], 2)
            self.assertEqual(stats["one_size_candidate"], 0)
            f.truncate(8 + len(header) + 9)
            f.seek(0)
            with self.assertRaises(ValueError):
                tensor_sizes(f)

    def test_trace_is_online_and_excludes_ambiguous_copies(self):
        events = [b"vrs-copy H 1 65536", b"vrs-copy U 3 65536", b"vrs-copy H 2 70000"]
        summary = score(copies(events * 3))
        self.assertEqual(summary["uploads"], 6)
        self.assertEqual(summary["predictions"], 1)
        self.assertEqual(summary["matches"], 1)
        self.assertEqual(summary["matched_bytes"], 70000)
        with self.assertRaises(ValueError):
            score(copies(events + [b"vrs-copy truncated"]))
