"""CPU topology, disposable thread planning, and paired inference measurements."""
import json
import struct
import unittest

from experiment.cache_layout import select_cores, windows_cores
from experiment.thread_layout import plan
from tools.replay_placement import ARCHIVE, PAIRS, compare, tuning, validate


class PlacementTest(unittest.TestCase):
    def test_hybrid_respects_node_core_reservations_and_mask(self):
        def record(cpu, core, node, level, flags):
            return struct.pack("<IIIH6B12x", 32, 0, cpu + 10, 0, cpu, core, 0, node, level, flags)

        buf = b"".join(record(*row) for row in [
            (0, 0, 0, 1, 0), (1, 0, 0, 1, 0), (2, 1, 0, 1, 0),
            (3, 2, 0, 0, 0), (4, 3, 0, 0, 2), (5, 4, 0, 0, 6), (6, 5, 1, 0, 0)])
        cores = windows_cores(buf)
        self.assertEqual(select_cores(cores, set(cores), "performance", 2), {0, 2})
        self.assertEqual(select_cores(cores, {1, 2, 3}, "performance", 2), {1, 2})
        self.assertEqual(select_cores(cores, set(cores), "efficiency", 2), {3, 5})
        with self.assertRaises(ValueError):
            select_cores(cores, set(cores), "efficiency", 3)
        with self.assertRaises(ValueError):
            select_cores({0: cores[0]}, {0}, "performance", 1)
        for bad in (buf[:-1], buf + buf, bytes(8), struct.pack("<II", 8, 0)):
            with self.assertRaises(ValueError):
                windows_cores(bad)

    def test_thread_budget(self):
        groups = [{i, i + 1} for i in range(0, 8, 2)]
        eligible = set(range(8))
        samples = {i: (1, 0.9) for i in range(7)}
        samples.update({2: (12, 0.6), 9: (40, 0.01)})
        for mode in ("hint", "fixed", "isolate", "split"):
            assignments = plan(groups, eligible, samples, mode)
            self.assertEqual(assignments[0][0], 2)
            self.assertEqual({tid for tid, _ in assignments}, set(range(7)))
            cpus = [cpu for _, mask in assignments for cpu in mask]
            self.assertLessEqual(set(cpus), eligible)
            if mode != "split":
                self.assertEqual(len(set(cpus)), len(cpus))
            if mode in ("isolate", "split"):
                self.assertFalse(any(groups[0].intersection(mask) for _, mask in assignments[1:]))
        samples[8] = (1, 0.8)
        with self.assertRaises(ValueError):
            plan(groups, eligible, samples, "isolate")
        for bad in ({}, {i: (1, 1) for i in range(9)}):
            with self.assertRaises(ValueError):
                plan(groups, eligible, bad, "fixed")

    def test_main_and_fresh_control(self):
        rows = validate(json.loads(ARCHIVE.read_bytes()))
        self.assertEqual(sum(map(len, rows.values())), 252)
        for key in ("combined", "combined-fresh", "reverse", "reverse-fresh", "seven", "seven-fresh",
                    "layout", "layout-fresh", "small", "small-fresh"):
            before, after = PAIRS[key]
            self.assertEqual(compare(rows, before, after), [])
            pair = tuning(rows, key)
            expected = "small-spread7" if key.startswith("small") else "spread7"
            self.assertEqual(pair["candidates"][0]["name"], expected)
            a = pair["baseline"]["trials"]
            b = pair["candidates"][0]["trials"]
            self.assertEqual(len(b), 12)
            self.assertEqual([r["case"] for r in a], [r["case"] for r in b])
            self.assertLessEqual(20 * sum(r["elapsed_us"] for r in b),
                                 19 * sum(r["elapsed_us"] for r in a))

    def test_missing_launch_or_lost_reverse_order(self):
        data = json.loads(ARCHIVE.read_bytes())
        order = data["launch_order"]
        i, j = order.index("first4"), order.index("spread7")
        order[i], order[j] = order[j], order[i]
        with self.assertRaisesRegex(ValueError, "both trial orders"):
            validate(data)
        order[i], order[j] = order[j], order[i]
        del data["runs"]["small-fresh-spread7"]
        with self.assertRaisesRegex(ValueError, "Incomplete placement matrix"):
            validate(data)

    def test_bad_layout_or_slot_count(self):
        data = json.loads(ARCHIVE.read_bytes())
        runs = data["runs"]
        for record, field, value in [(runs["spread7"], "workers", 4), (runs["first4"], "cpu_affinity", []),
                                     (runs["fixed7"]["placement"], "cpus", [[63]] * 8),
                                     (runs["spread6"]["config"], "expert_slots", "9000")]:
            old, record[field] = record[field], value
            with self.assertRaises(ValueError):
                validate(data)
            record[field] = old
