import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from experiment import agent, catalog, recipes
with patch.dict(sys.modules, catalog=catalog, recipes=recipes):
    from experiment import launcher


class AgentSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "apps.v1.json"
        config = patch.object(recipes, "config_path", return_value=root / "apps.xml")
        config.start()
        self.addCleanup(config.stop)
        self.row = dict(Name="Local server", File=sys.executable, Folder=str(root),
                        Arguments="--host 127.0.0.1 --port 8080", Adapter="llama",
                        Variables="LLAMA_API_KEY=@file:/local/private")

    def test_preview_checked_atomic_write_and_repeat(self):
        batch = [self.row, dict(self.row, Name="Another model")]
        plan = agent.configure(batch)
        self.assertFalse(self.path.exists())
        self.assertEqual(plan["changes"][1]["same_port"], ["Local server"])
        self.assertNotIn("private", json.dumps(plan))
        with self.assertRaises(ValueError):
            agent.configure([self.row], plan["preview"])
        self.assertFalse(self.path.exists())
        result = agent.configure(batch, plan["preview"])
        self.assertEqual(len({r["id"] for r in result["changes"]}), 2)
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            agent.configure(batch, plan["preview"])
        same = agent.configure(batch, agent.configure(batch)["preview"])
        self.assertEqual([r["action"] for r in same["changes"]], ["keep", "keep"])
        with self.assertRaises(ValueError):
            agent.configure([dict(self.row, Name="new"), dict(self.row, Rank="3")])
        self.assertEqual(self.path.read_bytes(), original)

    def test_rejects_invalid_launch_settings(self):
        for change in (dict(Id="forced"), dict(File="relative"), dict(Variables="API_KEY=secret"),
                       dict(Arguments="--port 9 --port 10"), dict(Arguments="--api-key abc --port 9"),
                       dict(Arguments=""), dict(Variables="LD_PRELOAD=x")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                agent.configure([dict(self.row, **change)])
        self.assertFalse(self.path.exists())

    def test_status_does_not_expose_credentials(self):
        app = catalog.normalize(dict(self.row, Id="test"))
        data = launcher.snapshot([app], dict(instances={"port8080":dict(row="test", token="instance123",pid=123)}))
        with patch.object(agent, "dispatch", return_value=data):
            output = json.dumps(agent.status())
        for private in ("instance123", "LLAMA_API_KEY", "private", "Arguments", "Folder"):
            self.assertNotIn(private, output)

    def controller(self, instances=None):
        state = dict(instances=instances or {}, device={}, transfers=[])
        for mocked in (patch.object(launcher, "DATA", self.path.parent),
                       patch.object(launcher, "config_path", recipes.config_path),
                       patch.object(launcher, "state", return_value=state),
                       patch.object(agent, "dispatch", side_effect=lambda **cmd: launcher.dispatch(cmd))):
            mocked.start()
            self.addCleanup(mocked.stop)
        return state

    def test_patch_and_remove_share_the_desktop_revision(self):
        state = self.controller()
        path = self.path.with_name("app definition.json")
        path.write_text(json.dumps(self.row))
        old = agent.main(["status"])["revision"]
        create = ["add", str(path), "--revision"]
        added = agent.main([*create, old])
        first = added["changes"][0]["id"]
        rev = added["revision"]
        self.assertEqual(agent.main([*create, rev])["changes"][0]["action"], "keep")
        with self.assertRaises(ValueError):
            agent.main([*create, old])
        original = catalog.read(self.path)[0]
        path.write_text('{"Rank":"3"}')
        state["instances"]["port8080"] = dict(row=first, pid=5678, token="private", gpu="Parked")
        with self.assertRaises(ValueError):
            agent.main(["remove", first, "--revision", rev])
        agent.main(["update", first, str(path), "--revision", rev])
        self.assertEqual(catalog.read(self.path), [dict(original, Rank="3")])
        current = agent.main(["get", first])
        self.assertEqual(current["row"]["pid"], 5678)
        self.assertEqual(current["row"]["rank"], 3)
        self.assertNotIn("private", json.dumps(current))
        state["instances"].clear()
        for cmd in (["update", first, str(path)], ["remove", first]):
            with self.assertRaises(ValueError):
                agent.main([*cmd, "--revision", rev])
        agent.main(["remove", first, "--revision", current["revision"]])
        self.assertEqual(agent.main(["status"])["rows"], [])
        self.assertTrue(path.is_file())

    def test_private_read_is_explicit_and_never_overwrites(self):
        self.controller()
        catalog.write(self.path, [dict(self.row, Id="local")])
        private = self.path.with_name("settings.json")
        cmd = ["get", "local", "--output", str(private)]
        result = agent.main(cmd)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("Folder", json.dumps(result))
        saved = json.loads(private.read_bytes())
        self.assertNotIn("Id", saved)
        self.assertEqual(saved["Variables"], self.row["Variables"])
        with self.assertRaises(FileExistsError):
            agent.main(cmd)

    def test_invalid_patch_and_racing_desktop_change(self):
        self.controller()
        base = [dict(self.row, Id="a"), dict(self.row, Id="b", Name="Second")]
        catalog.write(self.path, base)
        rev = agent.status()["revision"]
        for change in ({"Id":"b"}, {}, [], {"Rank":"7"}, {"Name":" SECOND "},
                       {"Variables":"ACCESS_TOKEN=private"}, {"File":"relative"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                agent.update("a", change, rev)
        self.assertEqual(agent.status()["revision"], rev)

        def race(**cmd):
            if cmd["op"] == "save":
                catalog.write(self.path, [base[1]])
            return launcher.dispatch(cmd)

        with patch.object(agent, "dispatch", side_effect=race), self.assertRaises(ValueError):
            agent.update("a", {"Rank":"1"}, rev)
        self.assertEqual([r["Id"] for r in catalog.read(self.path)], ["b"])

    def test_later_agent_can_only_stop_the_observed_instance(self):
        live = dict(row="a", pid=777, token="first")
        row = launcher.snapshot([catalog.normalize(dict(self.row, Id="a"))],
                                dict(instances={"port8080":live}))
        with patch.object(agent, "dispatch", return_value=row) as run:
            selected = agent.status()["rows"][0]["instance_id"]
            cmd = ["stop", "a", "--instance", selected]
            agent.main(cmd)
            run.assert_called_with(op="stop", id="a", token="first")
            run.reset_mock()
            live["token"] = "replacement"
            with self.assertRaises(ValueError):
                agent.main(cmd)
            run.assert_called_once_with(op="list")
            with self.assertRaises(ValueError):
                agent.main(["stop", "a"])

    def test_busy_refusal_hides_controller_details(self):
        with patch.dict(sys.modules, launcher=launcher), patch.object(launcher, "dispatch") as run:
            for detail in ("This app is busy. Retry when its work finishes.",
                           "App is busy. Stop it when the current job finishes."):
                run.side_effect = RuntimeError("private path: " + detail)
                with self.assertRaisesRegex(ValueError, "^App is busy") as caught:
                    agent.main(["stop", "a", "--token", "secret"])
                self.assertNotIn("private", str(caught.exception))

    def test_gpu_check_returns_only_verified_measurements(self):
        def run(args, **kwargs):
            self.assertIn("--gpu", args)
            Path(args[-1]).write_text(json.dumps(dict(passed=True, test="test", revision="a",
                manifest_sha256="b", result=dict(switches=5, bytes=64), private="omit")))
            return subprocess.CompletedProcess(args, 0)
        with patch.object(launcher,"lab_progress",return_value=None), patch.object(subprocess,"run",side_effect=run) as proc:
            with self.assertRaises(ValueError):
                launcher.check_gpu({"instances":{"a":1}})
            proc.assert_not_called()
            result = launcher.check_gpu({"instances":{}})
            self.assertEqual(result["bytes"],64)
            self.assertNotIn("private",result)
        with patch.object(launcher, "lab_progress",return_value={"state":"Running"}), self.assertRaises(ValueError):
            launcher.check_gpu({"instances":{}})
