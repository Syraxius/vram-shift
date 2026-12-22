"""Guard the scope, order and output claims in the three-worker chart."""
import json
import unittest

from tools.replay_three import ROOT, measure, replay


class ThreeWorkerTests(unittest.TestCase):
    def setUp(self):
        self.reference = json.loads((ROOT / "evidence/three-way-4090.json").read_bytes())
        self.row = json.loads((ROOT / "evidence/three-performance.json").read_bytes())["runs"][0]

    def test_nested_timings(self):
        samples, medians = replay()
        self.assertEqual(len(samples), 3)
        for row in samples + [medians]:
            self.assertTrue(0 < row["first_ms"] < row["reply_ms"] < row["resume_ms"] < row["video_ms"])

    def test_different_output(self):
        self.row["video"]["pixels_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "pixels"):
            measure(self.row, self.reference)

    def test_replaced_process(self):
        self.row["same_instances"] = False
        with self.assertRaisesRegex(ValueError, "launch"):
            measure(self.row, self.reference)

    def test_no_kernel_checks(self):
        for event in self.row["transfers"]:
            if event["kind"] == "restored":
                event.update(gpu_checked_bytes=0, readback_bytes=event["logical_bytes"])
        with self.assertRaisesRegex(ValueError, "GPU check"):
            measure(self.row, self.reference)

    def test_late_reply(self):
        events = self.row["events"]
        reply = next(e for e in events if e["event"] == "response")
        image = [e["prompt_id"] for e in events if e["event"] == "submitted"][1]
        reply["ms"] = next(e["ms"] for e in events if e.get("prompt_id") == image and e.get("value") == 3)
        events.sort(key=lambda e: e["ms"])
        with self.assertRaisesRegex(ValueError, "Missed"):
            measure(self.row, self.reference)
