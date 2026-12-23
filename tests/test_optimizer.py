"""Offline validation of the local controls behind the tuning report."""
import json
import unittest

from tools.replay_optimizer import ARCHIVE, SUITES, paired, simulate


class OptimizerTest(unittest.TestCase):
    def test_native_inputs_and_rejected_digests(self):
        data = json.loads(ARCHIVE.read_bytes())
        for suite in SUITES:
            result = paired(data, suite)
            ref = result["baseline"]["trials"]
            self.assertGreaterEqual(len(ref), 3)
            for profile in result["candidates"]:
                cases = profile["trials"]
                self.assertEqual([t["case"] for t in ref], [t["case"] for t in cases])
                changes = sum(a["output_sha256"] != b["output_sha256"]
                              for a, b in zip(ref, cases))
                self.assertEqual(changes, {"spec": 3, "hybrid": 1}.get(profile["name"], 0))
        data["runs"]["vwave3"]["repeat-stream"]["output_sha256"][0] = "a" * 64
        with self.assertRaises(ValueError):
            paired(data, "fresh")

    def test_replay_recorded_trace(self):
        data = json.loads(ARCHIVE.read_bytes())
        values = list(simulate(data))
        self.assertEqual(len(values), 264)
        control = next(v for v in values if v["budget_mib"] == 512 and v["hook_us"] == 30)
        self.assertEqual(control["groups"], 17)
        self.assertEqual(control["predicted_overlap_us"], 43356)
        self.assertTrue(all(v["groups"] == 0 for v in values if not v["budget_mib"]))
        for overhead in set(v["hook_us"] for v in values):
            times = [v["predicted_overlap_us"] for v in values if v["hook_us"] == overhead]
            self.assertEqual(times, sorted(times))
