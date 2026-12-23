"""Check the transfer schedule against all legal subsets of small traces."""
from itertools import product
import unittest
from types import SimpleNamespace

from experiment.vramshift_prefetch.planner import cold_groups
from experiment.vramshift_prefetch.schedule import compile_plan


class ScheduleTest(unittest.TestCase):
    def test_global_optimum_and_pair_bound(self):
        for n in range(1, 6):
            for rows in product([(2, 20, 2), (14, 11, 4), (22, 17, 3)], repeat=n):
                for cap in [0, 3, 4, 6, 7, 8]:
                    chosen, benefit = compile_plan(rows, cap, 3)

                    def score(plan):
                        sizes = [size if i in plan else 0 for i, (_, _, size) in enumerate(rows)]
                        if any(x + y > cap for x, y in zip(sizes, sizes[1:])):
                            return -1
                        hooks = set(plan).union(i - 1 for i in plan)
                        return sum(min(rows[i - 1][1], rows[i][0]) for i in plan) - 3 * len(hooks)

                    options = ([i + 1 for i, x in enumerate(bits) if x]
                               for bits in product((False, True), repeat=n - 1))
                    self.assertNotIn(0, chosen)
                    self.assertEqual(score(chosen), benefit)
                    self.assertEqual(max(map(score, options)), benefit)

    def test_no_stall_or_unsuitable_trace(self):
        self.assertEqual(compile_plan([(0, 64, 1024), (0, 64, 1024)], 4096), ((), 0))
        for rows in ([], [(1, -2, 3)], [(True, 0, 1)], [(0, 1)], [(1, 1, 1)] * 4097):
            with self.assertRaises(ValueError):
                compile_plan(rows, 123)

    def test_residency_includes_straddling_ranges_and_skips_cached_weights(self):
        class Arena:
            base_addr = 512
            calls = 0

            def get_residency(self):
                self.calls += 1
                return [3, 0, 1]

        class Layer:
            _v_signature = object()

        arena = Arena()
        a, b, c, d = [Layer() for _ in range(4)]
        a._v = (arena, 512, 32 << 20)
        b._v = (arena, 511 + (32 << 20), 2)
        c._v = (arena, 512 + (32 << 20), 8)
        d._v = (arena, 512 + (64 << 20), 32)
        d._v_signature = None
        self.assertEqual(cold_groups([[a], [b], [c], [d]], {c}), {1, 3})
        self.assertEqual(arena.calls, 1)
        a._v = (SimpleNamespace(), 512, 64)
        self.assertEqual(cold_groups([[a]], {}), set())
