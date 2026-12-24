"""Reject mixed settings, stalled clients, lost turns and invented timing data."""
import unittest

from tools.replay_automatic import records
from tools.replay_fanout import guards, verify_pressure
from tools.replay_pacing import PACED, fresh, paired


class GraphPacing(unittest.TestCase):
    def test_fresh_processes(self):
        for gpu in PACED:
            grid = records(f"graph-fresh-{gpu}")
            self.assertEqual(len(grid), 18)
            for i, (slots, skew) in enumerate(((2, False), (1, False), (1, True))):
                with self.subTest(gpu=gpu, prompts=i):
                    times, varied, changed = fresh(grid[i*6:i*6+6], gpu, slots, skew)
                    self.assertEqual(len(times), 3)
                    self.assertEqual(varied, 0)
                    self.assertEqual(changed, [0, 2 if gpu == 4090 and i == 0 else 0, 0])
        fresh(records("graph-repeat-4070"), 4070, 1)

    def test_matched_crossover(self):
        for gpu in PACED:
            grid = records(f"graph-crossover-{gpu}")
            self.assertEqual(len(grid), 6)
            for i, (slots, skew) in enumerate(((2, False), (1, False), (1, True))):
                with self.subTest(gpu=gpu, prompts=i):
                    a, b, wins, variations, waits = paired(grid[i*2:i*2+2], gpu, slots, skew)
                    self.assertTrue(min(a, b, waits) > 0)
                    self.assertLessEqual(wins, 8)
                    self.assertEqual(variations, 8 if gpu == 4090 and i == 0 else 0)
        self.assertEqual(paired(records("graph-direct-4090"), 4090, 2, direct=True)[3:], (8, 0))

    def test_graph_pressure(self):
        guards(records("graph-guard-4090"), 4090, PACED)
        verify_pressure(records("graph-pressure-4090"), 4090, PACED[4090])

    def test_reject_phase_and_coverage_errors(self):
        rows = records("graph-crossover-4090")[4:]
        row = rows[0]
        task = row["batches"][1][0]
        for entry, key, bad in ((task, "digest", "0" * 64), (task, "generated", 128),
                                (task, "prompt_tokens", 196), (row, "order", "ABABABAB"),
                                (row, "waits", row["waits"][1:]),
                                (row["waits"][0], 1, [1]), (row["waits"][1], 0, [65]),
                                (row["waits"][1], 0, [64] * 200),
                                (row["history"][3], 0, ["parked", 2])):
            good = entry[key]
            entry[key] = bad
            with self.subTest(case=key), self.assertRaises(ValueError):
                paired(rows, 4090, 1, True)
            entry[key] = good
