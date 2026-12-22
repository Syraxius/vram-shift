"""The README medians must be reproducible without either test GPU."""
import json
import unittest

from tools.replay_unified import ARCHIVE, replay


class UnifiedMemoryEvidenceTests(unittest.TestCase):
    def test_public_comparisons(self):
        result = replay(json.loads(ARCHIVE.read_bytes()))
        for name, token, total in (
            ("windows_before", 4125, 38781),
            ("windows_after", 3781, 36203),
            ("windows_performance_before", 1640, 25187),
            ("windows_performance_after", 1547, 24063),
            ("video_plain", 40, 13696),
            ("video_direct", 36, 15449),
            ("image_plain", 40, 37192),
            ("image_direct", 38, 36766),
            ("image_before", 2380, 47601),
            ("image_managed", 1154, 47622),
            ("video_before", 2514, 26488),
            ("video_managed", 1335, 19643),
            ("video_paired_default", 2506, 26323),
            ("video_paired_managed", 1346, 19641),
            ("image_paired_default", 2411, 40191),
            ("image_paired_managed", 1147, 43734),
        ):
            self.assertEqual(result[name], dict(runs=3, first_token_ms=token, total_ms=total))

    def test_missing_steps_and_mismatches_are_rejected(self):
        for field, bad in (("first_token_ms", [1]), ("same_instances", False),
                           ("output_sha256", "0" * 64), ("matches_control", False),
                           ("handoff_ms", [0] * 11)):
            with self.subTest(field=field):
                doc = json.loads(ARCHIVE.read_bytes())
                doc["series"]["image_paired_managed"]["trials"][1][field] = bad
                with self.assertRaises(ValueError):
                    replay(doc)

    def test_concurrent_does_not_imply_a_scheduled_handoff(self):
        doc = json.loads(ARCHIVE.read_bytes())
        sample = doc["series"]["video_direct"]["trials"][0]
        self.assertNotIn("handoff_ms", sample)
        sample["before_finish"][0] = False
        with self.assertRaises(ValueError):
            replay(doc)

    def test_pressure_requires_a_real_shortfall_and_complete_readback(self):
        for field in ("verified_bytes", "each_mib"):
            doc = json.loads(ARCHIVE.read_bytes())
            doc["pressure"][field] -= 1
            with self.assertRaises(ValueError):
                replay(doc)
