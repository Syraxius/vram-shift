"""CPU-only model of the optional ComfyUI projection cache's guards."""
from contextlib import nullcontext
import json
import os
from types import SimpleNamespace
import unittest

from experiment.vramshift_prefetch.reuse import Discovery, ProjectionMemo, victims
from tools.replay_solo import ARCHIVE, paired


class Tensor:
    device = SimpleNamespace(type="cuda")
    ndim, dtype, shape = 1, "bf16", (4,)

    def __init__(self, data, inference=False):
        self.data = data
        self.inference = inference
        self._version = 0

    def numel(self):
        return 4

    def element_size(self):
        return 2

    def view(self, dtype):
        return self.data

    def clone(self):
        return Tensor(self.data, self.inference)

    def is_contiguous(self):
        return True

    def is_inference(self):
        return self.inference


class Linear:
    training, bias = False, None
    _forward_hooks, _forward_pre_hooks = (), ()

    def __init__(self, n):
        self.calls = 0
        self.weight = Tensor(n)

    def forward(self, x):
        self.calls += 1
        return Tensor(x.data * self.weight.data)


nn = SimpleNamespace(Linear=Linear)
ops = SimpleNamespace(disable_weight_init=nn, manual_cast=nn)


def fake_torch(free=1 << 30):
    return SimpleNamespace(nn=nn, Tensor=Tensor, bfloat16="bf16", uint8="u8",
                           cuda=SimpleNamespace(mem_get_info=lambda d: (free, free)),
                           is_autocast_enabled=lambda: False, no_grad=nullcontext,
                           inference_mode=nullcontext, equal=lambda a, b: a == b)


class ReuseTest(unittest.TestCase):
    @unittest.skipUnless(os.getenv("VRAMSHIFT_TEST_CUDA") == "1", "requires an idle CUDA test device")
    def test_real_bf16_reuse_and_invalidation(self):
        import torch
        torch.manual_seed(23)
        layers = [[torch.nn.Linear(64, 32, device="cuda", dtype=torch.bfloat16).eval()]
                  for _ in range(4)]
        cache = ProjectionMemo(torch, True, 1 << 20)

        def reference(x):
            return [layer.forward(x) for layer, in layers]

        def check(x):
            expected = reference(x)
            actual = cache.run(reference, x, (), {}, layers, ops)
            for want, got in zip(expected, actual):
                self.assertTrue(torch.equal(want.view(torch.uint8), got.view(torch.uint8)))
            return actual

        with torch.no_grad():
            x = torch.randn((4, 64), device="cuda", dtype=torch.bfloat16)
            check(x)[1].zero_()
            check(x.clone())[2].add_(2)
            self.assertEqual((cache.hits, cache.checks), (3, 1))
            check(x + 1)
            self.assertEqual(cache.hits, 0)
            layers[1][0].weight.add_(1)
            check(x)
            self.assertEqual(cache.hits, 2)
            with torch.inference_mode():
                check(x.clone())
                self.assertEqual((cache.hits, cache.checks), (2, 3))

    def test_competing_outputs_must_pay_for_evicted_results(self):
        retained = {"a": (10, 9), "b": (10, 5), "c": (20, 4)}
        self.assertEqual(victims(retained, 20, 5), ["c"])
        self.assertIsNone(victims(retained, 25, 9))
        self.assertEqual(victims(retained, 25, 10), ["c", "b"])
        self.assertIsNone(victims(retained, 41, 100))
        self.assertEqual(victims(retained, 0, 0), [])

    def test_reject_changed_weight_and_compare_changed_input_once(self):
        self.invoke(Tensor(2))
        self.assertTrue(self.memo.reusable(Tensor.device))
        self.invoke(Tensor(3))
        self.assertEqual((self.memo.hits, self.memo.checks, self.memo.invalidations), (0, 1, 2))
        self.b.weight._version += 1
        self.assertFalse(self.memo.reusable(Tensor.device))

    def test_single_app_digest_replay(self):
        recorded = json.loads(ARCHIVE.read_bytes())
        expected = dict(sweep=6, placement=12, short=8, long=3, pilot=8)
        expected.update({"fresh-text": 6, "fresh-video": 6, "pilot-long": 3})
        for suite, n in expected.items():
            result = paired(recorded, suite)
            self.assertEqual(len(result["baseline"]["trials"]), n)
            for candidate in result["candidates"]:
                self.assertEqual(len(candidate["trials"]), n)
        recorded["runs"]["long"]["profiles"]["child-reuse"]["digest_sequence_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            paired(recorded, "long")
        recorded["runs"]["short-reverse"]["seeds"].reverse()
        with self.assertRaises(ValueError):
            paired(recorded, "short")

    def setUp(self):
        self.memo = ProjectionMemo(fake_torch(), True, 32)
        self.a, self.b, self.c = Linear(1), Linear(2), Linear(3)
        self.layers = [[self.a], [self.b], [self.c]]

    def invoke(self, x, executor=None):
        if executor is None:
            def executor(t):
                return [layer.forward(t) for layer in (self.a, self.b, self.c)]
        return self.memo.run(executor, x, (), {}, self.layers, ops)

    def test_discovery_uses_distinct_owners_and_object_identity(self):
        d = Discovery()
        x, other = Tensor(2), Tensor(2)
        self.assertFalse(d.shared(0, x))
        self.assertFalse(d.shared(0, x))
        self.assertFalse(d.shared(1, other))
        self.assertTrue(d.shared(2, x))
        self.assertFalse(d.shared(3, other))

    def test_snapshot_and_hits_do_not_alias_outputs(self):
        self.invoke(Tensor(8))[1].data = -5
        result = self.invoke(Tensor(8))
        self.assertEqual([v.data for v in result], [8, 16, 24])
        self.assertEqual((self.memo.hits, self.memo.checks), (2, 1))
        result[1].data = -4
        self.assertEqual(self.invoke(Tensor(8))[1].data, 16)
        self.assertEqual([m.calls for m in (self.a, self.b, self.c)], [3, 1, 1])
        self.assertEqual(self.memo.used, 24)
        self.assertIsNone(self.memo.recent)
        self.assertIsNone(self.memo.discovery)

    def test_new_input_weight_and_patch_bypass(self):
        self.invoke(Tensor(3))
        self.assertEqual(self.invoke(Tensor(5))[2].data, 15)
        self.assertEqual(self.memo.hits, 0)
        self.b.weight._version += 1
        self.b.weight.data = 9
        self.c.weight = Tensor(10)
        self.assertEqual([t.data for t in self.invoke(Tensor(3))], [3, 27, 30])
        self.assertEqual(self.memo.hits, 0)
        self.c.weight_function = [object()]
        self.invoke(Tensor(3))
        self.assertEqual(self.c.calls, 4)

    def test_in_place_change_and_unversioned_input(self):
        self.invoke(Tensor(2))

        def mutate(t):
            a = self.b.forward(t)
            t.data += 1
            if not t.is_inference():
                t._version += 1
            return a.data, self.c.forward(t).data

        for inference in (True, False):
            self.assertEqual(self.invoke(Tensor(2, inference), mutate), (4, 9))
            self.assertEqual((self.memo.hits, self.memo.checks), (1, 2))
        self.memo.versioned = False
        self.invoke(Tensor(2))
        self.assertEqual(self.memo.checks, 2)

    def test_budget_low_memory_and_cancellation(self):
        self.memo = ProjectionMemo(fake_torch(1), True, 32)
        self.invoke(Tensor(3))
        self.assertEqual(self.memo.used, 0)
        self.memo = ProjectionMemo(fake_torch(), True, 32)
        self.layers.extend([[Linear(4)], [Linear(5)]])

        def interrupt(t):
            for layer, in self.layers:
                layer.forward(t)
            raise RuntimeError("cancel")

        with self.assertRaisesRegex(RuntimeError, "cancel"):
            self.invoke(Tensor(3), interrupt)
        self.assertEqual(self.memo.used, 32)
        self.assertIsNone(self.memo.recent)
        self.assertTrue(all("forward" not in vars(m) for m, in self.layers))
