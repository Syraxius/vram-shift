"""Independent checks on the live-arrival tests and their controls."""
import unittest

from tools.replay_automatic import records
from tools.replay_arrival import ACTIVE, compare, interrupted, validate_controls


class BusyPair(unittest.TestCase):
    def test_live_queued_and_solo(self):
        for gpu in ACTIVE:
            for name, width in (("live", 2), ("queue", 1), ("single", 4)):
                with self.subTest(gpu=gpu, scenario=name):
                    varied, groups = compare(records(f"arrival-{name}-{gpu}"), gpu, width, name == "single")
                    self.assertEqual(varied, int(gpu == 4090 and name == "live"))
                    for token, first, burst1, burst2, last, session in groups:
                        self.assertLessEqual(token, first)
                        self.assertLessEqual(first, last)
                        self.assertAlmostEqual((burst1 + burst2) / 2, last, delta=.011)
                        self.assertGreater(session, burst1 + burst2)

    def test_growth_recovery_pressure_and_idle(self):
        for gpu in ACTIVE:
            self.assertEqual(validate_controls(gpu), 8)

    def test_do_not_mix_other_models_or_schedules(self):
        rows = records("arrival-live-4070")
        for key, value in (("library", "native"), ("model_sha256", "0" * 64),
                           ("server_sha256", "f" * 64), ("slot_context", 4096),
                           ("delay_ms", 400), ("shared_kv", True), ("adapter", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                compare([*rows[:2], dict(rows[2], **{key: value}), *rows[3:]], 4070)
        with self.assertRaises(ValueError):
            compare(rows[:-1], 4070)
        rows[2]["history"][2][0] = ["active", 3]
        with self.assertRaises(ValueError):
            compare(rows, 4070)

    def test_render_preserves_frames_replies_and_live_grants(self):
        rows = records("arrival-render-4070")
        self.assertEqual(len(interrupted(rows)), 2)
        for entry, key, wrong in ((rows[0]["renders"][1], "rgb", "0" * 64),
                                  (rows[2]["replies"][2], "digest", "0" * 64),
                                  (rows[4]["renders"][1], "turns", [2, 3]),
                                  (rows[7]["renders"][1], "step", 0)):
            original = entry[key]
            entry[key] = wrong
            with self.assertRaises(ValueError):
                interrupted(rows)
            entry[key] = original

    def test_matches_are_per_task_and_wave(self):
        rows = records("arrival-live-4090")
        target = rows[2]["batches"][0][0]
        for wrong in (rows[0]["batches"][0][1], rows[0]["batches"][1][0]):
            target["digest"] = wrong["digest"]
            with self.assertRaises(ValueError):
                compare(rows, 4090)
