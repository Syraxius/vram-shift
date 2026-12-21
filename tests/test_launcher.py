from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from experiment import catalog, recipes
from experiment.controller import Controller
from experiment.run import SCHEDULER
from tools.evaluate import verify_linux_pair, verify_linux_basalt
with patch.dict(sys.modules, catalog=catalog, recipes=recipes):
    from experiment import launcher


class Desktop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.xml = self.folder / "apps.xml"
        self.row = dict(Id="custom", Name="A & B", Rank="1", File=sys.executable, Folder=tmp.name,
                        Arguments='--name "My app" --port 19000', Variables="APP_TOKEN=@file:./secret")
        root = ET.Element("ArrayOfPreset")
        item = ET.SubElement(root, "Preset")
        for k, v in self.row.items():
            ET.SubElement(item, k).text = v
        ET.ElementTree(root).write(self.xml)
        self.path = catalog.migrate(self.xml)

    def test_migration_is_idempotent_and_original_survives(self):
        original = self.xml.read_bytes()
        rows = catalog.read(self.path)
        self.assertEqual({k: rows[0][k] for k in self.row}, self.row)
        self.assertEqual(rows[0]["AutoPin"], "false")
        catalog.write(self.path, [])
        self.assertEqual(catalog.read(catalog.migrate(self.xml)), [])
        self.assertEqual(original, self.xml.read_bytes())

    def test_invalid_updates_preserve_last_file(self):
        data = self.path.read_bytes()
        for change in ({"Id": "../foo"}, {"Url": "file:///test"}, {"Variables": "a"*1048576},
                       {"Rank": "5"}, {"Adapter": "other"}, {"Standalone": "yes"}):
            with self.assertRaises(ValueError):
                catalog.write(self.path, [dict(self.row, **change)])
            self.assertEqual(data, self.path.read_bytes())
        with self.assertRaises(ValueError):
            catalog.write(self.path, [self.row, self.row])
        with patch.object(Path, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                catalog.write(self.path, [])
        self.assertEqual(data, self.path.read_bytes())

    def test_old_view_cannot_overwrite_or_remove_live(self):
        revision = catalog.revision(catalog.read(self.path))
        cmd = dict(op="remove", id="custom", revision=revision)
        with self.assertRaises(ValueError):
            catalog.change(self.path, cmd, {"custom"})
        catalog.change(self.path, dict(cmd, op="save", app=dict(self.row, Rank="3")), {"custom"})
        with self.assertRaises(ValueError):
            catalog.change(self.path, cmd, {})
        self.assertEqual(catalog.read(self.path)[0]["Rank"], "3")

    def test_shared_port_status_and_foreign_stop(self):
        live = dict(row="custom", token="fresh", gpu="Parked", pid=12)
        data = dict(instances={"port19000": live}, outside=[])
        first, second = launcher.snapshot([self.row, dict(self.row, Id="other")], data)["rows"]
        self.assertEqual(first["status"], "Parked")
        self.assertEqual(second["status"], "Port in use")
        self.assertIsNone(second["instance"])
        with (patch.object(launcher, "DATA", self.folder), patch.object(launcher, "state", return_value=data),
              patch.object(launcher, "config_path", return_value=self.xml)):
            for target, token in (("custom","old"), ("other","fresh")):
                with self.assertRaises(ValueError):
                    launcher.dispatch({"op":"stop","id":target,"token":token})

    def test_unknown_schema_is_never_reinitialized(self):
        self.path.write_text('{"schema":2,"apps":[]}')
        with self.assertRaises(ValueError):
            catalog.read(catalog.migrate(self.xml))

    def test_interrupt_requires_live_eligible_owner_after_replay(self):
        with ExitStack() as stack:
            c = Controller(stack, SCHEDULER)
            request = "interrupt image 1 llm 1"
            self.assertEqual(c("claim image"), "image 1")
            self.assertEqual(c(request), "denied")
            self.assertEqual(c("restored image 1"), "ok")
            for args in ("image 1 llm 0", "image 1 llm yes", "image 1 image 1",
                         "image 1 video 1", "video 1 llm 1", "image 2 llm 1"):
                self.assertEqual(c("interrupt " + args), "denied")
            c.process.kill()
            c.process.wait()
            self.assertEqual(c(request), "ok")
            self.assertEqual(c("pause image 1"), "ok")
            self.assertEqual(c(request), "denied")

    def test_admit_checks_driver_epoch_and_phase_even_after_controller_loss(self):
        with ExitStack() as stack:
            c = Controller(stack, SCHEDULER)
            self.assertEqual(c("claim llm"),"llm 1")
            self.assertEqual(c("admit llm 1 1 1"),"denied")
            self.assertEqual(c("restored llm 1"), "ok")
            c.process.kill()
            c.process.wait()
            self.assertEqual(c("admit llm 1 1 1"),"ok")
            for request in ("llm 0 1 1", "image 1 1 1", "llm 1 0 1", "llm 1 1 0"):
                self.assertEqual(c("admit "+request), "denied")
            self.assertEqual(c("pause llm 1"),"ok")
            self.assertEqual(c("admit llm 1 1 1"),"denied")

    def test_evidence_checks_content_and_restores(self):
        root = Path(__file__).resolve().parents[1] / "evidence"
        a,b = [json.loads((root/f"linux-pair-{order}-4070.json").read_bytes())
               for order in ("normal", "reverse")]
        verify_linux_pair(a,b)
        with self.assertRaises(ValueError):
            verify_linux_pair(a, dict(b, events=a["events"] + b["events"]))
        basalt = json.loads((root/"linux-basalt-4070.json").read_bytes())
        verify_linux_basalt(basalt)
        with self.assertRaises(ValueError):
            verify_linux_basalt(dict(basalt, second="1"*64))
        for field, value in (("replies", []), ("events", []), ("same_instances", False),
                             ("qwen",["0"*64]), ("wan", b["wan"][:-1])):
            with self.assertRaises(ValueError):
                verify_linux_pair(a, dict(b, **{field:value}))
