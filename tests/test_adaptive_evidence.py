"""Recompute the published medians and check the archived workflow and output fields."""
import hashlib
import json
from pathlib import Path
from statistics import median
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AdaptiveEvidence(unittest.TestCase):
    def test_paired_workload(self):
        data = json.loads((ROOT / "evidence/adaptive.json").read_bytes())
        graph = (ROOT / "workflows/wan-4070.json").read_bytes()
        self.assertEqual(hashlib.sha256(graph).hexdigest(), data["graph_sha256"])
        self.assertEqual(len(data["frame_sha256"]), 9)
        self.assertEqual(len(data["reply_sha256"]), 3)
        self.assertTrue(all(data["validation"].values()))
        for name, token, total, trips in (
            ("exclusive", 2269, 27510, [3, 3, 3]),
            ("joint", 38, 13084, [0, 0, 0]),
            ("exclusive_recheck", 2258, 28042, [3]),
            ("default_before", 2648, 32434, [3, 3, 3]),
            ("default_after", 2034, 25002, [3, 0, 3]),
        ):
            batch = data["batches"][name]
            self.assertEqual([s["round_trips"] for s in batch], trips)
            self.assertEqual(median(s["total_ms"] for s in batch), total)
            self.assertEqual(median(t for s in batch for t in s["first_token_ms"]), token)
            for sample in batch:
                self.assertEqual(sample["mode"] == "concurrent", sample["round_trips"] == 0)
                self.assertEqual(len(sample["sent_ms"]), len(data["steps"]))
                for sent, first, end in zip(sample["sent_ms"], sample["first_token_ms"],
                                            sample["completion_ms"], strict=True):
                    self.assertTrue(0 <= first <= end and sent + end <= sample["total_ms"])

        before, after = (data["probes"][k] for k in ("plain", "managed"))
        self.assertEqual(before["types"], [2, 2])
        self.assertEqual(after["types"], [2, 3])
        self.assertEqual(before["torch"]["types"], [2, 2])
        self.assertEqual(after["torch"]["types"], [3, 3])
        self.assertEqual(before["torch"]["output_sha256"], after["torch"]["output_sha256"])
