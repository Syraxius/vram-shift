"""Faults at the process boundary must stop the handoff."""
import sys
import unittest
from unittest.mock import Mock, call, patch

from experiment.run import BUDGET, Child, acquire, run_turn, schedule


class ScriptedWorker:
    """One logical allocation per client and two checkpoints, with real Lean replies."""

    def __init__(self, size, grants):
        self.size, self.grants, self.epoch = size, grants, 0
        self.turns = 0

    def request(self, message):
        if message.startswith("go "):
            self.turns += 1
            self.epoch = int(message.split()[1])
            self.grants.append(self.size)
            if self.turns == 1:
                return f"alloc {self.epoch} {self.size}"
            if self.turns == 2:
                return f"saved {self.epoch} 4096 {BUDGET}"
            if self.turns == 3:
                return f"free {self.epoch} 0"
        if message == f"allocated 0 {BUDGET - self.size}":
            return f"saved {self.epoch} 4096 {BUDGET}"
        if message == f"released {BUDGET}":
            return f"freed {self.epoch}"
        raise AssertionError(f"unexpected worker command {message!r}")


class SupervisorTests(unittest.TestCase):
    def test_three_clients_with_compiled_scheduler(self):
        for bursts, order in [(False, [1, 3, 3, 3, 2, 2, 2, 1, 1]), (True, [1, 3, 2] * 3)]:
            grants = []

            def start_worker(stack, mode, rounds, first_mib):
                return ScriptedWorker(first_mib * 2**20, grants), 4096

            with self.subTest(bursts=bursts), patch("experiment.run.start", start_worker), \
                    patch("experiment.run.finish") as finish, patch("builtins.print"):
                schedule("linux", rounds=2, bursts=bursts, multi=True)
                self.assertEqual(finish.call_count, 3)
                self.assertEqual(grants, [mib * 2**20 for mib in order])

    def test_grants_are_sequential_and_pending(self):
        policy = Mock()
        policy.request.return_value = "image 6"
        self.assertEqual(acquire(policy, ["video", "image"], 5), ("image", 6))
        for bad in ("", "denied", "llm 6", "video 5", "image 7", "video -1",
                    "video 6 extra", f"image {2**64}"):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                policy.request.return_value = bad
                acquire(policy, ["video", "image"], 5)

    def test_worker_identity_comes_from_supervisor(self):
        policy, worker = Mock(), Mock()
        worker.request.side_effect = ["alloc 2 1", "free 2 0", "freed 2"]
        policy.request.side_effect = [f"allocated 0 {BUDGET-256}", f"released {BUDGET}"]
        self.assertEqual(run_turn(policy, worker, "video", 2, 4096), "finished")
        self.assertEqual(policy.request.call_args_list, [
            call("alloc video 2 1"), call("free video 2 0")])
        self.assertEqual(worker.request.call_args_list, [
            call("go 2"), call(f"allocated 0 {BUDGET-256}"), call(f"released {BUDGET}")])

    def test_denied_allocation_does_not_end_turn(self):
        policy, worker = Mock(), Mock()
        worker.request.side_effect = ["alloc 3 512", f"saved 3 4096 {BUDGET}"]
        policy.request.return_value = "denied"
        self.assertEqual(run_turn(policy, worker, "llm", 3, 4096), "saved")
        worker.request.assert_called_with("denied")

    def test_invalid_worker_messages_never_reach_policy(self):
        for bad in ("freed 1", f"saved 1 4096 {BUDGET}", f"saved 2 8192 {BUDGET}",
                    "saved 2 4096 64", "freed 2 extra", "free 1 0", "alloc 2 -1",
                    "free 2 NaN", f"alloc 2 {2**64}", "alloc llm 2 1", ""):
            with self.subTest(bad=bad):
                policy, worker = Mock(), Mock()
                worker.request.return_value = bad
                with self.assertRaises(RuntimeError):
                    run_turn(policy, worker, "video", 2, 4096)
                policy.request.assert_not_called()

    def test_corrupt_alloc_reply_stops_worker(self):
        for bad in ("ok", "released 0", "allocated 1 0", "allocated -256 0",
                    f"allocated 0 {BUDGET+256}", "allocated 0", ""):
            with self.subTest(bad=bad):
                policy, worker = Mock(), Mock()
                worker.request.return_value = "alloc 1 512"
                policy.request.return_value = bad
                with self.assertRaises(RuntimeError):
                    run_turn(policy, worker, "llm", 1, 4096)
                worker.request.assert_called_once_with("go 1")

    def test_partial_or_oversized_event_is_not_a_checkpoint(self):
        for line, error in [("freed 1", "unexpected EOF"), ("x" * 256, "oversized")]:
            with self.subTest(error=error):
                child = Child([sys.executable, "-c", f"print({line!r}, end='')"])
                try:
                    with self.assertRaisesRegex(RuntimeError, error):
                        child.read()
                finally:
                    child.close()
