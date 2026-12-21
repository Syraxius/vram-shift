from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from experiment.lab import Lab
from experiment.matrix import schedule, checkpoint, bind


class WindowsMatrixTests(unittest.TestCase):
    def test_cold_factorial_order(self):
        trials = list(schedule(10))
        self.assertEqual(len(trials), 320)
        self.assertEqual(len(set(trials)), len(trials))
        for i in range(0, len(trials), 4):
            chunk = trials[i:i+4]
            self.assertTrue(all(t[:-1] == chunk[0][:-1] for t in chunk))
            modes = ["solo", "managed", "deferred", "interrupt"]
            self.assertEqual([t[-1] for t in chunk], modes[::-1] if chunk[0][3] % 2 else modes)

    def test_checkpoint_integrity_and_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            key = bind(root, {"runtime":"a"})
            row = dict(trial=0, order="image-llm", mode="solo", manifest=key, failure="preserve")
            checkpoint(root, row)
            self.assertEqual(key, bind(root, {"runtime":"a"}))
            with self.assertRaises(ValueError):
                bind(root, {"runtime":"b"})
            with self.assertRaises(ValueError):
                checkpoint(root, dict(row, failure="changed"))
            self.assertEqual(json.loads((root/"observations.jsonl").read_bytes()), row)

    def test_foreground_work_and_thermal_hold(self):
        with tempfile.TemporaryDirectory() as temp:
            lab = Lab("matrix", 320, Path(temp))
            for gpu, busy in [("24000,0,80", False), ("24000,0,50", True), ("18000,0,50",False),
                              ("24000,75,50",False)]:
                with patch("subprocess.check_output", return_value=gpu), patch(
                        "time.sleep", side_effect=lambda s: lab.stop.touch()):
                    self.assertFalse(lab.ready("room", busy=lambda _: busy))
                    self.assertEqual(json.loads(lab.status.read_bytes())["state"], "Stopped")
                    lab.stop.unlink()

    def test_stop_resume_and_failed_group(self):
        from experiment import matrix
        from types import SimpleNamespace
        import os
        import sys
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=False):
            root = Path(temp)
            count = []
            first = Lab("matrix", 32, root)
            def trial(row, opts, out):
                count.append(tuple(row[k] for k in ("workload", "context", "order", "mode")))
                if len(count) == 2:
                    first.stop.touch()
                if len(count) == 4:
                    raise RuntimeError("fault")
            pilot = SimpleNamespace(WAN=root, digest=lambda f: "digest", manifest=lambda o: dict(ctx=o.context),
                                    control=lambda *args: dict(reply_digest="abc", token_digest="xyz"),
                                    trial=trial)
            args = SimpleNamespace(resume=None, pins=None, repeat=1, wan_reserve=6.5, lean=root,
                                   partial=False, parallel_save=True)
            def archive(folder):
                return list(map(json.loads, (folder / "observations.jsonl").read_bytes().splitlines()))
            with patch.dict(sys.modules, pilot=pilot), patch("subprocess.check_output",return_value="22000,0,50"), \
                    patch.object(matrix, "desktop_busy", return_value=False), \
                    patch.object(matrix, "compare",return_value=[]), patch.object(matrix, "load_archive", archive), \
                    patch.object(matrix.shutil, "disk_usage",return_value=SimpleNamespace(free=10 << 30)), \
                    patch("traceback.print_exc"), patch("builtins.print"):
                matrix.run(first, args)
                self.assertEqual(first.done, 2)
                args.resume = first.run
                resumed = Lab("matrix", 32, root)
                matrix.run(resumed, args)
                self.assertEqual((resumed.done, resumed.failed), (28, 1))
                self.assertEqual(len(set(count)), len(count))
                self.assertEqual(len(count), 28)
                self.assertEqual(json.loads(resumed.status.read_bytes())["state"], "Failed")
                args.pins = 0
                with self.assertRaises(ValueError):
                    matrix.run(Lab("matrix", 32, root), args)

    def test_offline_report_tracks_missing_and_duplicate_observations(self):
        from tools.matrix_report import report
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            plan = dict(repeats=10, protocol=1, code={}, pins=0, partial=False, save=True,
                        wan_reserve=6.5)
            (root / "plan.json").write_text(json.dumps(plan))
            self.assertEqual(report(root)["missing"], 320)
            group = root / "wan-16384"
            group.mkdir()
            path = group / "observations.jsonl"
            row = dict(trial=0, order="image-llm", workload="wan", context=16384, mode="solo")
            path.write_text(json.dumps(dict(row, failure="error"))+"\n")
            self.assertEqual(report(root)["failures"], {"wan-16384":"failed trial"})
            self.assertFalse(report(root)["timing_pass"])
            path.write_text((json.dumps(row)+"\n")*2)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                report(root)
            path.write_text(json.dumps(row)+"\n")
            (group / "inputs.json").write_text(json.dumps(dict(runner={}, pins_mib=0, partial=False,
                save_lanes=True, return_tokens=True, comfy_flags=["--reserve-vram","6.5"])))
            (group / "controls.json").write_text("{}")
            with patch("tools.matrix_report.load_archive",return_value=[row]):
                self.assertEqual(report(root)["observed"], 1)
                self.assertFalse(report(root)["complete"])
                plan["wan_reserve"] = 3.5
                (root / "plan.json").write_text(json.dumps(plan))
                with self.assertRaisesRegex(ValueError, "reserve"):
                    report(root)
