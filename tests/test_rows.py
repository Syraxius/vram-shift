"""Row identity, argument integrity and lifetime isolation, with no Windows services."""
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from experiment import model_session as session, recipes, residency


class RowTests(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, recipes=recipes, residency=residency)
        modules.start()
        self.addCleanup(modules.stop)
        self.token = "a" * 32
        def fake(row):
            port = {"mrf": 18093, "base": 18093, "image": 8188, "deepseek": 8090, "unbound": 8090}.get(row)
            if not port:
                raise ValueError("unknown")
            return dict(Id=row, Arguments="--port " + str(port), Adapter={8188:"comfy", 18093:"llama", 8090:"basalt"}[port])
        catalog = patch.object(recipes, "entries", return_value=[fake(row) for row in
            ("mrf", "base", "image", "deepseek", "unbound")])
        catalog.start()
        self.addCleanup(catalog.stop)
        self.catalog = catalog

    def test_stop_requires_both_row_and_launch_generation(self):
        for row, other, service in (("mrf", "base", "llm"), ("unbound", "deepseek", "basalt")):
            with self.subTest(row=row):
                live = {service: dict(row=row, token=self.token)}
                close = "close-" + row + "-" + self.token
                self.assertEqual(session.check_request(close, live), (service, row, self.token))
                for action in (close.replace(row, other), close[:-1] + "f", "open-" + row,
                               "open-" + other, "close-image-" + self.token):
                    with self.assertRaises(RuntimeError):
                        session.check_request(action, live)
                self.assertEqual(session.check_request("open-image", live), ("image", "image", None))
                with self.assertRaises(RuntimeError):
                    session.check_request(close, {})

    def test_malformed_commands_never_dispatch(self):
        for command in ("open-../app", "open-image-extra", "close-base", "close-base-xyz",
                        "close-base-" + "f"*31, "open-UNKNOWN", "stop", "open-"):
            with self.assertRaises(ValueError):
                session.check_request(command, {})

    def test_old_session_never_receives_global_stop(self):
        with (patch.object(session, "current", return_value={"ports": {"image": 12}}),
              patch.object(session, "shutdown") as shutdown, self.assertRaises(RuntimeError)):
            session.row_action("close-image-" + self.token)
        shutdown.assert_not_called()

    def test_only_target_idle_state_matters(self):
        api = SimpleNamespace(run=lambda b, fn, *a: fn(*a))
        with patch.dict(sys.modules, inference=api):
            image = Mock()
            image.api.return_value = {"queue_running": [123], "queue_pending": []}
            llm = Mock()
            llm.http.return_value = 200, [{"is_processing": False}]
            self.assertTrue(session.can_close({"llm": llm}, None))
            image.api.assert_not_called()
            self.assertFalse(session.can_close({"image": image}, None))
            llm.http.assert_called_once_with("/slots")
            basalt = Mock()
            for busy, count, expected in ((False, 0, True), (True, 0, False), (False, 1, False)):
                basalt.api.return_value = dict(busy=busy, queued=count)
                self.assertEqual(session.can_close({"basalt": basalt}, None), expected)

    def test_row_cleanup_leaves_sibling_stack_open(self):
        with ExitStack() as outer:
            stacks = {key: outer.enter_context(ExitStack()) for key in ("llm", "image")}
            cleanups = {key: Mock() for key in stacks}
            for key in stacks:
                stacks[key].callback(cleanups[key])
            workers = {"llm": Mock(), "image": Mock()}
            broker = Mock(clients=workers.copy(), classes={})
            session.release("llm", stacks, workers, broker)
            broker.unregister.assert_called_once_with("llm", broker.clients["llm"])
            cleanups["llm"].assert_called_once()
            cleanups["image"].assert_not_called()
            self.assertEqual(list(stacks), ["image"])
            self.assertEqual(list(workers), ["image"])

    def test_custom_xml_preserves_exact_arguments_and_rank(self):
        self.catalog.stop()
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "my worker.exe"
            exe.touch()
            exe.chmod(0o700)
            path = Path(folder) / "apps.xml"
            args = '--label "my custom job" --threads 3'
            data = dict(Id=self.token, File=str(exe), Folder=folder, Rank="1", Arguments=args)
            catalog = ET.Element("ArrayOfPreset")
            item = ET.SubElement(catalog, "Preset")
            for key, value in data.items():
                ET.SubElement(item, key).text = value
            ET.ElementTree(catalog).write(path)
            with patch.object(recipes, "defaults", return_value=[]):
                row = recipes.resolve(self.token, path)
                self.assertEqual(row["Rank"], 1)
                self.assertEqual(recipes.custom_command(row), f'"{exe}" {args}')
                with self.assertRaises(ValueError):
                    recipes.resolve("e"*32, path)

    def test_id_and_name_do_not_select_command_or_endpoint(self):
        for name in ("mrf", "image", "new_entry"):
            entry = dict(Id=name, File="C:/apps/example.exe", Arguments="--port=9987 --mode sample")
            self.assertEqual(session.job_for(entry), "port9987")
            self.assertEqual(recipes.custom_command(entry), "C:/apps/example.exe --port=9987 --mode sample")
            entry["Arguments"] = "--other"
            self.assertEqual(session.job_for(entry), "row_" + name)

    def test_environment_is_per_app_and_protects_control_handles(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "value"
            key.write_text("secret-fixture")
            values = recipes.environment(dict(Variables=f"custom=two words\nAPP_KEY=@file:{key}"))
            self.assertEqual(values, {"CUSTOM": "two words", "APP_KEY": "secret-fixture"})
            for key in ("NVSB_READ", "nvsb_write", "CUDA_INJECTION64_PATH"):
                with self.assertRaises(ValueError):
                    recipes.environment(dict(Variables=f"{key}=fake"))

    def test_pinned_snapshot_cap_is_explicit_and_bounded(self):
        self.assertNotIn("NVSB_PINNED_MIB", recipes.environment({}))
        for size in ("0", "64", "20480"):
            self.assertEqual(recipes.environment(dict(Variables="nvsb_pinned_mib=" + size)),
                             {"NVSB_PINNED_MIB": size})
        for size in ("", "-1", "20481", "all", "@file:bogus", "42GB"):
            with self.assertRaises(ValueError):
                recipes.environment(dict(Variables="NVSB_PINNED_MIB=" + size))

    def test_refused_start_does_not_stop_the_running_sibling(self):
        client = Mock()
        stacks = {"image": ExitStack()}
        workers = {"image": client}
        broker = Mock(classes={}, clients={"image": client}, budget=None)
        inference = SimpleNamespace(run=Mock(), Muse=Mock(), Comfy=Mock(), check_files=Mock())
        cleanup = Mock()

        def fail(stack, b, job, preset, logs):
            stack.callback(cleanup)
            raise RuntimeError("No CUDA handshake")

        with (patch.dict(sys.modules, inference=inference),
              patch.object(recipes, "start_configured", side_effect=fail),
              self.assertRaisesRegex(RuntimeError, "handshake")):
            session.start_worker(self.token, self.token, 0, stacks, broker, None, workers, {"Rank": 1, "Adapter": "cuda", "Arguments": ""})
        cleanup.assert_called_once()
        broker.unregister.assert_not_called()
        self.assertEqual(workers, {"image": client})
        self.assertEqual(list(stacks), ["image"])
        stacks["image"].close()

