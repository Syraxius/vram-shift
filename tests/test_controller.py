from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from experiment.controller import Controller
from experiment.desktop import Budget, Capacity
from experiment.lab import Lab
from experiment.recipes import pin_limit
from experiment.residency import Report
from experiment.run import SCHEDULER


class Recovery(unittest.TestCase):
    def test_restart_on_either_side_of_each_grant(self):
        with ExitStack() as stack:
            p = Controller(stack, SCHEDULER)
            for epoch in (1, 2):
                self.assertEqual(p("claim image"), f"image {epoch}")
                for before, after in [("restore", "restored"), ("open", "opened"),
                                      ("pause", "pause"), ("copy", "copied"), ("unmap", "parked")]:
                    p.process.kill()
                    p.process.wait()
                    self.assertEqual(p("claim llm"), "denied")
                    with self.assertRaises(RuntimeError):
                        p.authorize(before, "image", epoch-1)
                    with self.assertRaises(RuntimeError):
                        p.authorize(before, "llm", epoch)
                    p.authorize(before, "image", epoch)
                    if after == "opened":
                        p.opened("image", epoch)
                        with self.assertRaises(RuntimeError):
                            p.authorize("open", "image", epoch)
                    else:
                        self.assertEqual(p(f"{after} image {epoch}"), "ok")
                    if after == "pause":
                        self.assertEqual(p(f"drained image {epoch}"), "ok")
                self.assertFalse(p.journal)
            self.assertEqual(p.restarts, 10)

    def test_capacity_saturates(self):
        with ExitStack() as stack:
            p = Controller(stack, SCHEDULER)
            b = Budget(p, lambda: Capacity(24576, 22000, 90000, 60000, 65536))
            auto = pin_limit(dict(Variables="NVSB_PINNED_MIB=auto"))
            self.assertIsNone(auto)
            self.assertIsNone(pin_limit(dict(AutoPin="true")))
            self.assertEqual(pin_limit(dict(AutoPin="true", Variables="NVSB_PINNED_MIB=32")), 32)
            self.assertEqual(pin_limit({}), 0)
            self.assertEqual(b.reserve("worker", 0, 19456, auto).pins, 8160)
            b.reserve("peer", 0, 19456, auto)
            self.assertLessEqual(sum(x.pins+32 for x in b.rows.values()), 65536 // 4)
            b.sample = lambda: Capacity(24576, 5000, 60000, 30000, 65536)
            self.assertEqual(b.keep("worker", "peer", 17000), 752)
            self.assertEqual(b.keep("worker", "peer", 16000), 0)

    def test_transfer_reports(self):
        r = Report.parse("copied 1 2 100 100 1 2 3 0 200 0 40", "copied", 1)
        self.assertEqual((r.copied, r.tracked-r.charge), (40,100))
        for rest in ("200 0 101", "99 0 0", "200 201 1"):
            with self.assertRaises(RuntimeError):
                Report.parse("copied 1 2 100 100 1 2 3 0 "+rest, "copied", 1)

    def test_stop_only_affects_current_batch(self):
        with tempfile.TemporaryDirectory() as d, patch("subprocess.check_output", return_value="22000,0,44.5"):
            a, b = Lab("demo", 5, Path(d)), Lab("demo", 5, Path(d))
            a.stop.touch()
            self.assertFalse(a.ready("test"))
            self.assertTrue(b.ready("test"))
