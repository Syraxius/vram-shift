"""No GPU. Exercise the live broker, the compiled Lean protocol and bad control events."""
import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

from experiment.residency import Broker, LIMIT, Report
from experiment.run import Child, SCHEDULER


class LivePolicyTests(unittest.TestCase):
    def setUp(self):
        child = Child([SCHEDULER, "--live"])
        self.addCleanup(child.close)
        self.policy = child.request
        self.broker = Broker(child.request)
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_every_wrong_phase_and_wrong_owner_is_denied(self):
        events = ("restored", "pause", "drained", "copied", "parked")
        self.assertEqual(self.policy("claim"), "denied")
        self.assertEqual(self.policy("choose video image llm"), "llm")
        for epoch in (1, 2, 3):
            self.assertEqual(self.policy("claim video image"), f"image {epoch}")
            for expected in events:
                self.assertEqual(self.policy("claim llm"), "denied")
                self.assertEqual(self.policy(f"{expected} video {epoch}"), "denied")
                self.assertEqual(self.policy(f"{expected} image {epoch-1}"), "denied")
                self.assertEqual(self.policy(f"{expected} image {epoch+1}"), "denied")
                for other in events:
                    if other != expected:
                        self.assertEqual(self.policy(f"{other} image {epoch}"), "denied")
                self.assertEqual(self.policy(f"{expected} image {epoch}"), "ok")
            self.assertEqual(self.policy(f"parked image {epoch}"), "denied")

    def test_invalid_native_reports(self):
        for bad in ("restored 1", "restored 1 1 1 2 3 4 5 6 extra", "opened 1 1 1 2 3 4 5 6",
                    "restored 2 1 1 2 3 4 5 6", "restored 1 1 2 1 3 4 5 6",
                    "restored 1 0 1 2 3 4 5 6", "restored 1 257 300 300 3 4 5 6",
                    f"restored 1 1 1 {LIMIT+1} 3 4 5 6", "restored 1 1 1 2 -1 0 0 0"):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                Report.parse(bad, "restored", 1)

    def wire(self, job, *events):
        if job not in self.broker.clients:
            self.broker.clients[job] = SimpleNamespace(writer=io.BytesIO())
            self.broker.notice(job, "ready")
        for event in events:
            self.broker.events.put((job, event))

    def start(self):
        self.wire("image", "need", "restored 1 0 0 0 0 0 0 0", "opened 1 0 0 0 0 0 0 0")
        self.broker.notice(*self.broker.events.get())
        self.broker.grant()

    def test_busy_retry_preserves_epoch_and_retention_until_drained(self):
        self.start()
        self.wire("image", "busy 1 1 4096 65536 20 2 0 1", "busy 1 1 4096 65536 21 2 0 1",
                  "drained 1 1 4096 65536 21 2 0 1", "copied 1 1 4096 65536 21 2 0 1",
                  "parked 1 1 4096 65536 21 2 0 1")
        self.assertEqual(self.broker.park_ready(2).submissions, 21)
        self.assertEqual(self.broker.clients["image"].writer.getvalue().splitlines()[2:],
                         [b"pause 1 2"] * 3 + [b"copy 1", b"unmap 1"])

    def test_unsupported_probe_does_not_retry_or_grant(self):
        self.start()
        self.wire("image", "blocked 1 1 4096 65536 20 2 0 1")
        with self.assertRaisesRegex(RuntimeError, "held resident"):
            self.broker.park_ready()
        self.assertEqual(self.broker.owner, "image")
        self.assertEqual(self.policy("claim llm"), "denied")
        self.assertEqual(self.broker.clients["image"].writer.getvalue().splitlines()[2:], [b"pause 1"])

    def test_missing_or_invalid_unmap_never_grants_another_job(self):
        self.start()
        self.wire("image", "drained 1 1 4096 65536 20 2 0 1",
                  "copied 1 1 4096 65536 20 2 0 1", "fault unmap 999")
        with self.assertRaisesRegex(RuntimeError, "fault unmap"):
            self.broker.park()
        self.assertEqual(self.broker.owner, "image")
        self.assertEqual(self.policy("claim llm"), "denied")
        self.assertEqual(self.broker.snapshots, {})

    def test_changed_copy_prevents_unmap(self):
        self.start()
        self.wire("image", "drained 1 1 4096 65536 20 2 0 1", "copied 1 1 4095 65536 20 2 0 1")
        with self.assertRaisesRegex(RuntimeError, "layout changed"):
            self.broker.park()
        self.assertNotIn(b"unmap", self.broker.clients["image"].writer.getvalue())
        self.assertEqual(self.policy("claim llm"), "denied")

    def test_incorrect_restore_never_opens_submissions(self):
        self.wire("llm", "restored 1 1 4000 65536 12 1 0 2")
        self.broker.pending.add("llm")
        self.broker.snapshots["llm"] = (1, 4096, 65536)
        with self.assertRaisesRegex(RuntimeError, "restored layout"):
            self.broker.grant()
        self.assertEqual(self.broker.clients["llm"].writer.getvalue(), b"restore 1\n")
        self.assertEqual(self.policy("claim image"), "denied")

    def test_racing_demand_is_retained_and_priority_is_enforced(self):
        self.start()
        self.wire("llm", "need")
        self.wire("image", "need", "drained 1 1 4096 65536 20 2 0 1",
                  "copied 1 1 4096 65536 20 2 0 1", "parked 1 1 4096 65536 20 2 0 1")
        self.broker.park()
        self.assertEqual(self.broker.pending, {"image", "llm"})
        self.wire("llm", "restored 2 0 0 0 0 0 0 0", "opened 2 0 0 0 0 0 0 0")
        self.broker.grant()
        self.assertEqual(self.broker.history, ["image", "llm"])
        self.assertEqual(self.broker.pending, {"image"})
        self.assertEqual(self.broker.clients["image"].writer.getvalue().splitlines(),
                         [b"restore 1", b"open 1", b"pause 1", b"copy 1", b"unmap 1"])

    def test_partial_restore_retries_same_epoch_without_early_launch(self):
        self.wire("image", "pressure 1 2 4096 131072 20 2 0 1",
                  "restored 1 2 4096 131072 20 2 0 1", "opened 1 2 4096 131072 20 2 0 1")
        self.broker.pending.add("image")
        self.broker.snapshots["image"] = (2, 4096, 131072)
        self.broker.grant()
        self.assertEqual(self.broker.clients["image"].writer.getvalue().splitlines(),
                         [b"restore 1", b"restore 1", b"open 1"])
        self.assertEqual((self.broker.retries, self.broker.restores, self.broker.epoch), (1, 1, 1))
        self.assertEqual(self.policy("claim llm"), "denied")

    def test_worker_death_aborts_wait(self):
        self.start()
        self.wire("image", "disconnected")
        with self.assertRaisesRegex(RuntimeError, "disconnected"):
            self.broker.pump()
        self.assertEqual(self.policy("claim llm"), "denied")

    def test_departed_requires_confirmed_exit_and_current_epoch(self):
        self.start()
        old = self.broker.clients["image"]
        old.proc = SimpleNamespace(poll=lambda: None)
        self.assertEqual(self.policy("departed llm 1"), "denied")
        self.assertEqual(self.policy("departed image 2"), "denied")
        with self.assertRaises(RuntimeError):
            self.broker.unregister("image", old)
        self.assertEqual(self.broker.owner, "image")
        old.proc = SimpleNamespace(poll=lambda: 0)
        self.broker.unregister("image", old)
        self.assertEqual(self.policy("departed image 1"), "denied")
        self.assertEqual(self.policy("claim llm"), "llm 2")

    def test_late_exit_and_demand_cannot_reach_replacement(self):
        self.start()
        old = self.broker.clients["image"]
        old.proc = SimpleNamespace(poll=lambda: 0)
        self.broker.snapshots["image"] = (1, 4096, 65536)
        self.broker.pending.add("image")
        self.broker.unregister("image", old)
        self.assertFalse(self.broker.pending or self.broker.ready or self.broker.snapshots)
        self.wire("image")
        for line in ("ready", "need", "disconnected"):
            self.broker.events.put(("image", line, old))
        self.broker.pump(0)
        self.assertFalse(self.broker.pending)
        self.assertIsNone(self.broker.owner)

    def test_multiple_rows_can_share_a_priority(self):
        self.broker.classes.update(a="llm", b="llm", c="video")
        self.broker.history.append("a")
        self.wire("b", "restored 1 0 0 0 0 0 0 0", "opened 1 0 0 0 0 0 0 0")
        self.broker.pending.update(("a", "b", "c"))
        self.broker.grant()
        self.assertEqual(self.broker.owner, "b")
        self.assertEqual(self.broker.pending, {"a", "c"})
        self.assertEqual(self.broker.candidates(self.broker.pending | {"b"})["llm"], "a")
