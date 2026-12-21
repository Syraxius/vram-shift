"""Faults are injected in a fake driver. Live tests use the same Lean policy."""
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from experiment.controller import Controller
from experiment.run import ROOT, SCHEDULER


@unittest.skipUnless(sys.platform == "linux" and importlib.util.find_spec("psutil"), "native Linux dependencies")
class LinuxSessionTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(ROOT/"experiment"), *sys.path]):
            import linux_session
        self.mod = linux_session
        stack = self.stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.s = linux_session.Session(stack)
        self.s.policy = Controller(stack, SCHEDULER)
        self.s.publish = lambda: None
        stack.enter_context(patch.object(linux_session, "available", return_value=22000))
        stack.enter_context(patch.object(linux_session, "gpu", return_value={"vram_mib":8192}))
        self.s.driver = types.SimpleNamespace(expect=lambda *args: None, call=lambda *args: None)
        self.w = types.SimpleNamespace(row={"Id":"id","Rank":3}, rank="llm", token="live",
            engine=object(), proc=object(), gate=bytearray(16), phase="Parked", idle=lambda:True, count=0)
        self.w.gate[0], self.w.gate[8] = 1, 1

    def test_failed_restore_never_opens_and_retry_uses_new_epoch(self):
        def fail(_, op):
            if op == "Restore":
                raise RuntimeError("capacity")
        self.s.driver.call = fail
        with self.assertRaises(RuntimeError):
            self.s.grant(self.w)
        self.assertIsNone(self.s.owner)
        self.assertEqual(self.w.gate[0], 1)
        self.s.driver.call = lambda *args: None
        self.s.grant(self.w)
        self.assertEqual(self.s.epoch, 2)
        self.assertEqual(self.w.gate[0], 0)
        self.s.park()
        self.assertEqual(self.w.gate[0], 1)
        self.assertIsNone(self.s.owner)

    def test_checkpoint_failure_unlocks_original_before_retry(self):
        self.s.grant(self.w)
        calls = []
        def fail(_, op):
            calls.append(op)
            if op == "Checkpoint":
                raise RuntimeError("unsupported")
        self.s.driver.call = fail
        with self.assertRaises(RuntimeError):
            self.s.park()
        self.assertEqual(calls, ["Lock","Checkpoint","Unlock"])
        self.assertEqual(self.w.gate[0], 0)
        self.assertIs(self.w, self.s.owner)
        self.assertEqual(self.s.policy("phase llm 1"), "running")

    def test_busy_or_stale_stop_keeps_original(self):
        self.s.grant(self.w)
        self.w.idle = lambda: False
        self.s.workers["id"] = self.w
        for token in ("stale", "live"):
            with self.assertRaises(RuntimeError):
                self.s.command(dict(op="stop",id="id",token=token))
        with self.assertRaises(RuntimeError):
            self.s.park()
        self.assertEqual(self.w.gate[0], 0)
        self.assertIs(self.s.owner, self.w)

    def test_standalone_without_cuda_and_stale_stop(self):
        with tempfile.TemporaryDirectory() as temp:
            def invoke(op, **args):
                return json.loads(subprocess.check_output([sys.executable, "-EsB", ROOT/"experiment/launcher.py"],
                    env=dict(os.environ, XDG_CONFIG_HOME=temp),
                    input=json.dumps(dict(op=op, **args)).encode(), timeout=20))
            data = invoke("list")["result"]
            self.assertFalse(data["rows"])
            app = dict(Name="sleep", File="/bin/sleep", Folder=temp, Arguments="30", Standalone="true")
            self.assertTrue(invoke("save", app=app, revision=data["revision"])["result"])
            data = invoke("list")["result"]
            row = data["rows"][0]["app"]["Id"]
            self.assertTrue(invoke("start", id=row, revision=data["revision"])["result"])
            live = invoke("list")["result"]["rows"][0]["instance"]
            try:
                self.assertIn("error", invoke("stop", id=row, token="old"))
            finally:
                self.assertTrue(invoke("stop", id=row, token=live["token"])["result"])
            self.assertFalse(invoke("list")["result"]["rows"][0]["instance"])
