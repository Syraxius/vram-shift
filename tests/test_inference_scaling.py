"""Scheduling experiments and archived controls. No hardware access needed."""
from itertools import product
import json
import struct
import subprocess
import sys
import unittest
from experiment.cache_layout import cpu_list, spread, windows_masks
from experiment.copy_volume import copy_intervals
from tools.replay_inference_scaling import ARCHIVE, compare, tuning, validate, volume


class LayoutTest(unittest.TestCase):
    def test_cache_coverage(self):
        for sizes in product(range(1, 5), repeat=3):
            groups = [{4 * i + j for j in range(n)} for i, n in enumerate(sizes)]
            allowed = set.union(*groups)
            for count in range(1, len(allowed) + 1):
                cpus = spread(groups, allowed, count)
                self.assertEqual(len(set(cpus)), count)
                self.assertTrue(set(cpus) <= allowed)
                self.assertEqual(sum(bool(g.intersection(cpus)) for g in groups), min(count, 3))
                self.assertEqual(cpus, spread(groups[::-1], allowed, count))

    def test_windows_records_and_restricted_mask(self):
        def record(bits):
            return struct.pack("<IIB7xI18xHQH6x", 2, 56, 2, 0, 1, bits, 0)
        data = b"".join(record(15 << i) for i in range(16, 32, 4))
        masks = windows_masks(data)
        self.assertEqual(spread(masks, cpu_list("16-31"), 8), [16, 17, 20, 21, 24, 25, 28, 29])
        self.assertEqual(spread(masks, cpu_list("19-23,26,31"), 4), [19, 20, 26, 31])
        for bad in (data[:-1], bytes(8), data[3:]):
            with self.assertRaises(ValueError):
                windows_masks(bad)
        for groups, n in (([{0}], 2), ([{0, 1}, {1}], 1), ([{0, 1}], 3), ([{0, 1}], 0)):
            with self.assertRaises(ValueError):
                spread(groups, {0, 1}, n)

    def test_volume_boundaries(self):
        log = ["unrelated", "VRAMSHIFT_VOLUME 7 80 5 200 0 0 1 16",
               "VRAMSHIFT_VOLUME 8 92 6 240 0 0 1 16"]
        self.assertEqual(copy_intervals(log, 1), [
            dict(h2d=[1, 12], d2h=[1, 40], d2d=[0, 0], unspecified=[0, 0])])
        self.assertIsNone(copy_intervals([], 1))
        for bad in (log[::-1], log[1:2], log + ["VRAMSHIFT_VOLUME 1 2 3"]):
            with self.assertRaises(ValueError):
                copy_intervals(bad, 1)


class ScalingTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(ARCHIVE.read_bytes())

    def test_summary_cli(self):
        out = subprocess.check_output([sys.executable, "-B", str(ARCHIVE.parents[1] / "tools"
                                       / "replay_inference_scaling.py")], text=True)
        self.assertIn("combined_fresh", out)
        self.assertIn("72.69% GPU hits", out)

    def test_distinct_controls_and_counters(self):
        rows = validate(self.data)
        self.assertEqual(compare(rows, "original-4", "native-4"), [])
        self.assertEqual(compare(rows, "original-6", "native-6"), [])
        self.assertEqual(compare(rows, "large-4", "large-6"), ["p3072"])
        self.assertEqual(len(compare(rows, "fixed-9000", "adaptive-9000")), 8)
        for prefix in ("d", "p"):
            self.assertEqual(volume(rows["trace-4"], prefix), volume(rows["trace-6"], prefix))
        self.assertAlmostEqual(volume(rows["trace-9000"], "d")[1]["h2d"] / 2**20, 12.05, 2)

    def test_combined_control_and_fresh_pairs(self):
        rows = validate(self.data)
        for key in ("combined", "combined_fresh", "layout6", "fresh6", "auto6", "reverse6"):
            paired = tuning(rows, key)
            x, y = paired["baseline"], paired["candidates"][0]
            self.assertEqual(len(x["trials"]), 12)
            self.assertEqual(y["name"], "spread-6")
            for a, b in zip(x["trials"], y["trials"]):
                self.assertEqual(a["case"], b["case"])
                self.assertEqual(a["output_sha256"], b["output_sha256"])
                self.assertLess(b["elapsed_us"], a["elapsed_us"])

    def test_reject_swapped_controls_and_missing_counters(self):
        runs = self.data["runs"]
        for run, field, value in [(runs["trace-6"], "workers", 4),
                                  (runs["trace-6"]["rows"][2], "copies", {}),
                                  (runs["original-4"], "cpu_affinity", [1]),
                                  (runs["fresh-6"]["config"], "expert_slots", "9000")]:
            old, run[field] = run[field], value
            with self.assertRaises(ValueError):
                validate(self.data)
            run[field] = old
