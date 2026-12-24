"""Keep the Windows code-review chart tied to a complete, matching handoff."""
import copy
import unittest

from tools.replay_agent_render import windows_followup
from tools.replay_automatic import records


class WindowsFollowup(unittest.TestCase):
    def setUp(self):
        self.rows = records("muse-followup-4090")

    def test_comparison_groups(self):
        result = windows_followup(self.rows)
        self.assertEqual(result["launches_per_method"], 3)
        for values in result["median"].values():
            self.assertLess(values["first_token_ms"], values["answer_ms"])
            self.assertLess(values["answer_ms"], values["both_ms"])

    def test_rejects_unmatched_inputs_outputs_and_late_answers(self):
        for i, path, value in (
            (0, ("library",), "native"),
            (1, ("agents", "slot_context"), 2048),
            (0, ("windows_static",), False),
            (1, ("renders", 0, "rgb"), "0" * 64),
            (4, ("renders", 1, "frames"), 8),
            (2, ("agents", "replies", 0, "digest"), "1" * 64),
            (5, ("agents", "in_progress"), False),
            (0, ("agents", "start_ms"), 1000000),
            (4, ("final",), [2, 1]),
            (0, ("renders", 1, "turns"), [2, 2]),
            (2, ("agents", "ms"), 0),
        ):
            with self.subTest(row=i, path=path):
                rows = copy.deepcopy(self.rows)
                item = rows[i]
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = value
                with self.assertRaises(ValueError):
                    windows_followup(rows)
        with self.assertRaises(ValueError):
            windows_followup(self.rows[:-1])
