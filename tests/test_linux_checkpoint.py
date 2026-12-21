import hashlib
import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace

from experiment.checkpoint_report import validate
from experiment.desktop import Policy
from experiment.linux_checkpoint import LOCKED, PARKED, RUNNING, preflight, transition
from experiment.run import ROOT, SCHEDULER


class FakeDriver:
    def __init__(self, fail=None):
        self.fail = fail
        self.actions = []

    def call(self, proc, action):
        self.actions.append(action)
        if action == self.fail:
            raise RuntimeError("Injected failure")
        proc.state = dict(Lock=LOCKED, Checkpoint=PARKED, Restore=LOCKED, Unlock=RUNNING)[action]

    def expect(self, proc, expected):
        if proc.state != expected:
            raise RuntimeError("Wrong driver state")


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.policy = Policy(stack, SCHEDULER)
        self.proc = SimpleNamespace(state=RUNNING)
        self.assertEqual(self.policy("claim image"), "image 1")
        self.assertEqual(self.policy("restored image 1"), "ok")

    def test_demand_after_checkpoint(self):
        driver = FakeDriver()
        transition(driver, self.proc, self.policy, "image", 1, False)
        self.assertEqual(self.proc.state, PARKED)
        self.assertEqual(self.policy("claim image llm"), "llm 2")
        self.assertEqual(self.policy("departed llm 2"), "ok")
        self.assertEqual(self.policy("claim image"), "image 3")
        transition(driver, self.proc, self.policy, "image", 3, True)
        self.assertEqual(driver.actions, ["Lock", "Checkpoint", "Restore", "Unlock"])
        self.assertEqual(self.proc.state, RUNNING)
        self.assertEqual(self.policy("pause image 3"), "ok")

    def test_driver_failure_cannot_admit_a_peer(self):
        for action in ("Lock", "Checkpoint", "Restore", "Unlock"):
            with self.subTest(action=action), ExitStack() as stack:
                p = Policy(stack, SCHEDULER)
                proc = SimpleNamespace(state=RUNNING)
                driver = FakeDriver(fail=action)
                self.assertEqual(p("claim image"), "image 1")
                self.assertEqual(p("restored image 1"), "ok")
                with self.assertRaisesRegex(RuntimeError, "Injected"):
                    transition(driver, proc, p, "image", 1, False)
                    self.assertEqual(p("claim image"), "image 2")
                    transition(driver, proc, p, "image", 2, True)
                self.assertEqual(p("claim llm"), "denied")

    def test_stale_epoch_and_inconsistent_driver_state(self):
        driver = FakeDriver()
        with self.assertRaisesRegex(RuntimeError, "Refused"):
            transition(driver, self.proc, self.policy, "image", 0, False)
        self.proc.state = PARKED
        with self.assertRaisesRegex(RuntimeError, "Wrong driver"):
            transition(driver, self.proc, self.policy, "image", 1, False)
        self.assertFalse(driver.actions)
        self.assertEqual(self.policy("claim llm"), "denied")

    def test_headroom_on_laptop(self):
        info = dict(free_mib=6144, temperature_c=79)
        preflight(info, 4608, 13312, True)
        for stats, ram, ac in [(info | dict(free_mib=6143), 13312, True),
                               (info | dict(temperature_c=80), 13312, True),
                               (info, 13311, True), (info, 13312, False)]:
            with self.assertRaises(RuntimeError):
                preflight(stats, 4608, ram, ac)


class ReportTests(unittest.TestCase):
    def test_damaged_stopped_or_mislabelled_results_are_rejected(self):
        path = ROOT / "evidence/linux-checkpoint-4070.json"
        report = json.loads(path.read_bytes())
        data = path.with_suffix(".progress.jsonl").read_bytes()
        rows = [json.loads(line) for line in data.splitlines()]
        with self.assertRaisesRegex(ValueError, "changed"):
            validate(report, data + b" ")
        for edit in [dict(passed=False), dict(duration_s=86400), dict(rounds=5),
                     dict(result=report["result"] | dict(bytes=0))]:
            with self.assertRaises(ValueError):
                validate(report | edit, data)
        for edit in [dict(job="llm"), dict(freed_mib=4607), dict(epoch=7),
                     dict(elapsed_s=0), dict(temperature_c=80), dict(restore_ms=0)]:
            altered = rows[:-1] + [rows[-1] | edit]
            raw = "\n".join(map(json.dumps, altered)).encode()
            with self.assertRaises(ValueError):
                validate(report | dict(progress_sha256=hashlib.sha256(raw).hexdigest()), raw)
