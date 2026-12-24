"""Check the live four-request test against the single-process references."""
import unittest

from tools.replay_agent_render import ACTIVE, calibration, compare, large_context, records


class AgentRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.refs, cls.solo = calibration(records("agent-repeat-4070"))

    def test_outputs_by_task(self):
        for name, worker, expected in (("render", ACTIVE[4070], (5, 7)),
                                       ("direct", "native", (7, 8))):
            rows = records(f"agent-{name}-4070")
            times, matches = compare(rows, worker, self.refs)
            self.assertEqual(matches, expected)
            for _, first, complete, all_done, _, combined in times.values():
                self.assertTrue(0 < first <= complete <= all_done <= combined)
        self.assertEqual(self.solo["native"][1:], ([3, 1, 3, 2], 96))
        self.assertEqual(self.solo[ACTIVE[4070][:8]][1:], ([2, 1, 3, 2], 94))

    def test_capacity_limit(self):
        rows = records("agent-wide-4070")
        group, full, agreed = large_context(rows)
        self.assertTrue(0 < group < full)
        self.assertEqual(agreed, 8)
        rows[2]["reason"] = "unknown"
        with self.assertRaises(ValueError):
            large_context(rows)

    def test_do_not_count_a_failed_attempt_as_a_timed_trial(self):
        for index, field, value in ((1, "renders", []), (2, "failed", "live"),
                                    (3, "library", "native")):
            rows = records("agent-wide-4070")
            rows[index][field] = value
            with self.assertRaises(ValueError):
                large_context(rows)

    def test_wrong_context_or_late_completion(self):
        rows = records("agent-wide-4070")
        rows[0]["agents"]["slot_context"] = 2048
        with self.assertRaises(ValueError):
            large_context(rows)
        direct = records("agent-direct-4070")
        direct[1]["agents"]["in_progress"] = True
        with self.assertRaises(ValueError):
            compare(direct, "native", self.refs)

    def test_incorrect_controls(self):
        for key, wrong in (("repeated_wave", 1), ("slots", 1), ("slot_context", 8192),
                           ("model_sha256", "f"*64), ("library", "native")):
            rows = records("agent-repeat-4070")
            rows[1][key] = wrong
            with self.assertRaises(ValueError):
                calibration(rows)

    def test_inconsistent_interruption(self):
        for field, wrong in (("after", [3, 2]), ("before", [1, 1]), ("ms", 0),
                             ("start_ms", 30000), ("slots", 2), ("mode", "parallel")):
            rows = records("agent-render-4070")
            rows[1]["agents"][field] = wrong
            with self.assertRaises(ValueError):
                compare(rows, ACTIVE[4070], self.refs)

    def test_bad_output_or_overlapping_serial_requests(self):
        for target, field, wrong in (("render", "rgb", "f"*64),
                                     ("render", "step", 8), ("render", "frames", 8),
                                     ("reply", "offset", 0), ("reply", "task", 2),
                                     ("reply", "digest", "0"*64)):
            rows = records("agent-direct-4070")
            group = rows[1]
            item = group["renders"][1] if target == "render" else group["agents"]["replies"][1]
            item[field] = wrong
            with self.assertRaises(ValueError):
                compare(rows, "native", self.refs)
