import io
import sys
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from experiment import desktop, residency
from experiment.desktop import Budget, Capacity, Policy
from experiment.diagnostics import redact
from experiment.residency import Broker
from experiment.run import SCHEDULER


class DesktopTests(unittest.TestCase):
    def test_timed_kit_waits_until_last_round_and_observes_interruptions(self):
        with patch.dict(sys.modules, desktop=desktop, residency=residency):
            from experiment.kit import pace
        now = [500]
        def sleep(seconds):
            now[0] += seconds
        def tick(index, stop=None):
            pace(500, index, 721, 86400, stop, lambda: now[0], sleep)
        for i in range(721):
            tick(i)
        self.assertEqual(now[0], 86900)
        with self.assertRaisesRegex(RuntimeError, "Missed"):
            tick(719)
        with self.assertRaisesRegex(RuntimeError, "Stopped"):
            tick(720, SimpleNamespace(exists=lambda: True))
        with self.assertRaisesRegex(RuntimeError, "Missed"):
            pace(86900, 1, 2, 120, None, lambda: now[0], lambda _: sleep(60))

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.policy = Policy(stack, SCHEDULER)

    def broker(self):
        with patch.dict(sys.modules, desktop=desktop):
            b = Broker(self.policy, inference=True, desktop=True)
        b.budget.sample = lambda: Capacity(12288, 11264, 64000, 62000, 65536)
        return b

    def test_fifo_bound_and_burst(self):
        p = self.policy
        self.assertEqual(p("pick 1 249 0 llm/500"), "0")
        self.assertEqual(p("pick 1 250 0 llm/500"), "1")
        self.assertEqual(p("pick 2 298 0 llm/1"), "1")
        self.assertEqual(p("pick 1 1999 0 image/500"), "0")
        self.assertEqual(p("pick 1 2000 0 image/500 llm/50"), "2")
        self.assertEqual(p("pick 3 3000 249 llm/14999"), "0")
        self.assertEqual(p("pick 3 3000 0 llm/15000"), "1")
        self.assertEqual(p("pick 3 3000 0 image/59999"), "0")
        self.assertEqual(p("pick 3 3000 250 image/1"), "1")
        self.assertEqual(p("pick 3 3000 0 video/60000 image/60000 llm/10"), "1")
        self.assertEqual(p("pick 3 3000 0 llm/-1"), "denied")
        self.assertEqual(p("pick 3 3000 0 fake/5"), "denied")
        for i in range(100):
            self.assertEqual(p("pick 3 2400 100 video/60100 llm/2"), "1")

    def test_replay_every_phase_and_retired_epoch(self):
        for epoch in range(1, 4):
            self.assertEqual(self.policy("claim llm"), f"llm {epoch}")
            for step in ("restored", "pause", "drained", "copied", "parked"):
                self.policy.process.kill()
                self.policy.process.wait()
                self.assertEqual(self.policy("claim image"), "denied")
                self.assertEqual(self.policy(f"{step} llm {epoch-1}"), "denied")
                self.assertEqual(self.policy(f"{step} llm {epoch}"), "ok")
            self.assertEqual(self.policy.journal, [])
            self.policy.process.kill()
            self.policy.process.wait()
        self.assertEqual(self.policy("claim video"), "video 4")
        self.assertEqual(self.policy.restarts, 18)

    def test_exact_capacity_under_external_pressure(self):
        for total in (8192, 12288, 16384, 24576):
            b = Budget(self.policy, lambda: Capacity(total, total-1024, 102400, 64000, 65536))
            first = b.reserve("one")
            self.assertLessEqual(first.cap, total-2048)
            b.sample = lambda: Capacity(total, 1100, 102400, 64000, 65536)
            with self.assertRaisesRegex(RuntimeError, f"GPU short by {1180 if total == 24576 else 924} MiB"):
                b.reserve("two", 1024, 2024)
            self.assertEqual(list(b.rows), ["one"])
            self.assertEqual(b.reserve("two", 1024, 800).cap, 800)

    def test_commit_pins_and_scratch(self):
        b = Budget(self.policy, lambda: Capacity(24576, 22000, 15000, 12000, 16384))
        b.reserve("one", 0, 8000, 4000)
        with self.assertRaisesRegex(RuntimeError, "Host commit short by 112 MiB"):
            b.reserve("two", 0, 5000)
        with self.assertRaisesRegex(RuntimeError, "Pinned RAM short by 1 MiB"):
            b.reserve("two", 0, 4096, 33)
        b.reserve("two", 0, 4096, 32)

    def test_restore_pressure_yields_and_snapshot_survives(self):
        b = self.broker()
        b.budget.reserve("llm")
        b.clients["llm"] = SimpleNamespace(writer=io.BytesIO())
        b.snapshots["llm"] = (1, 1000, 4096)
        b.notice("llm", "ready")
        b.notice("llm", "need")
        b.events.put(("llm", "pressure 1 1 1000 4096 0 0 0 0"))
        b.grant("llm")
        self.assertIsNone(b.owner)
        self.assertIsNone(b.decide())
        self.assertEqual(b.snapshots["llm"], (1, 1000, 4096))
        self.assertEqual(self.policy("claim image"), "image 2")
        self.assertEqual(self.policy("restored image 2"), "ok")
        self.assertEqual(self.policy("rollback image 2"), "denied")

    def test_no_unmap_while_busy_or_blocked(self):
        b = self.broker()
        b.budget.reserve("llm")
        b.clients["llm"] = SimpleNamespace(writer=io.BytesIO())
        b.owner, b.epoch = "llm", 1
        self.policy("claim llm")
        self.policy("restored llm 1")
        for event in ("busy", "blocked"):
            b.events.put(("llm", event + " 1 1 1000 4096 0 0 0 0"))
            self.assertIsNone(b.park())
            self.assertEqual(self.policy("claim image"), "denied")
            self.assertEqual(b.owner, "llm")
        self.assertNotIn(b"unmap", b.clients["llm"].writer.getvalue())

    def test_no_private_fields_in_diagnostics(self):
        self.assertEqual(redact({"prompt": "hidden", "telemetry": {
            "epoch": "secret", "restored": 123, "key": "secret", "retries": -1}}), {"restored": 123})

    def test_async_exit_headroom_and_timeout(self):
        b = self.broker()
        readings = iter([Capacity(24564, 21637, 102400, 64000, 65536),
                         Capacity(24564, 22000, 102400, 64000, 65536)])
        b.budget.sample = lambda: next(readings)
        with patch.object(b, "pump") as pump:
            desktop.reserve_when_ready(b, "llm", 20480)
            pump.assert_called_once()
        self.assertEqual(b.budget.rows["llm"].cap, 20480)
        b.budget.sample = lambda: Capacity(24564, 21637, 102400, 64000, 65536)
        with self.assertRaisesRegex(desktop.CapacityError, "GPU short by 122 MiB"):
            desktop.reserve_when_ready(b, "image", 20480, timeout=0)
        self.assertEqual(list(b.budget.rows), ["llm"])
        with self.assertRaises(ValueError):
            desktop.reserve_when_ready(b, "image", 40000)
