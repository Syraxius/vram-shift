import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, call

from experiment.agent_loop import follow


class AgentEvents(unittest.TestCase):
    def test_alarm_keeps_the_existing_job(self):
        watcher = Mock(side_effect=["timeout", "completed"])
        advise = Mock(return_value="wait")
        follow("one", watcher, advise)
        self.assertEqual(watcher.call_args_list, [call("one", 1), call("one", 600)])
        advise.assert_called_once_with()

    def test_completion_or_failure_never_retries(self):
        for event in ("completed", "failed", "unknown"):
            watcher, advise = Mock(return_value=event), Mock()
            if event == "completed":
                follow("job", watcher, advise)
            else:
                with self.assertRaises(RuntimeError):
                    follow("job", watcher, advise)
            watcher.assert_called_once_with("job", 1)
            advise.assert_not_called()

    def test_escalation_and_repeated_alarm_are_bounded(self):
        for decision in ("alert", "unexpected", "wait"):
            watcher = Mock(return_value="timeout")
            with self.assertRaises(RuntimeError):
                follow("job", watcher, lambda: decision)
            self.assertEqual(watcher.call_count, 2 if decision == "wait" else 1)

    def test_recorded_round_trip(self):
        folder = Path(__file__).resolve().parents[1] / "evidence/rust-pilot"
        report = json.loads((folder/"agent-loop.json").read_bytes())
        self.assertTrue(report["passed"] and report["same_instances"] and report["prompt_id"])
        self.assertGreater(report["telemetry"]["restored"], 0)
        self.assertEqual(report["telemetry"]["retries"], 0)
        events = report["agent_events"]
        self.assertEqual([e["event"] for e in events],
            ["planned", "submitted", "alarm", "model_chose_wait", "completed", "verified_png", "reviewed_image"])
        self.assertEqual([e["ms"] for e in events], sorted(e["ms"] for e in events))
        self.assertEqual(hashlib.sha256((folder/"teapot.png").read_bytes()).hexdigest(), report["image_sha256"])
        self.assertEqual(hashlib.sha256((folder/"review.txt").read_bytes()).hexdigest(), report["review_sha256"])
