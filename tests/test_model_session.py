"""Session identity and stop tests without a local GPU or user processes."""
import unittest
from unittest.mock import patch

from experiment import model_session as session


class InferenceSessionTests(unittest.TestCase):
    def test_requires_both_ports_and_the_same_parent(self):
        state = dict(broker=9, ports={"image": 11, "llm": 12})
        self.assertTrue(session.owned(state, state["ports"], lambda pid: 9))
        self.assertFalse(session.owned(state, state["ports"], lambda pid: 9 if pid == 11 else 7))
        for live in ({}, {"image": 11}, {"image": 12, "llm": 11}, {"image": 11, "llm": 14}):
            self.assertFalse(session.owned(state, live, lambda pid: 9))

    def test_existing_unmanaged_service_blocks_start_and_stop(self):
        for action in ("start", "check", "stop"):
            with (self.subTest(action=action),
                  patch.object(session, "current", side_effect=RuntimeError("Occupied")),
                  patch.object(session.subprocess, "Popen") as launch,
                  self.assertRaisesRegex(RuntimeError, "Occupied")):
                session.main(action)
            launch.assert_not_called()

    def test_reuse_has_no_second_launch(self):
        state = dict(broker=9, ports={"image": 11, "llm": 12})
        with (patch.object(session, "current", return_value=state),
              patch.object(session.subprocess, "Popen") as launch,
              patch("builtins.print")):
            session.main("start")
            launch.assert_not_called()

    def test_shutdown_requires_confirmation_from_both_clients(self):
        idle = dict(queue_running=[], queue_pending=[])
        free = [dict(is_processing=False)]
        self.assertTrue(session.idle(idle, free))
        for queue in ("queue_running", "queue_pending"):
            self.assertFalse(session.idle(idle | {queue: [["job"]]}, free))
        self.assertFalse(session.idle(idle, free + [dict(is_processing=True)]))
        self.assertFalse(session.idle(idle, []))

    def test_individual_first_start_and_attach_in_both_orders(self):
        for first, second in (("llm", "image"), ("image", "llm")):
            single = {"broker": 12, "ports": {first: 21}}
            both = {"broker": 12, "ports": {first: 21, second: 22}}
            with (self.subTest(first=first), patch("builtins.print"),
                  patch.object(session, "current", side_effect=[None, single, single, both]),
                  patch.object(session, "launch", return_value=single) as launch,
                  patch.object(session, "extend", return_value=both) as extend):
                session.main("start-" + first)
                launch.assert_called_once_with("start-" + first)
                session.main("start-" + first)
                extend.assert_not_called()
                session.main("start-" + second)
                extend.assert_called_once_with(single, second, 131072)
                session.main("start")
                launch.assert_called_once()
                extend.assert_called_once()

    def test_probe_distinguishes_partial_session_from_external_port(self):
        ports = {"llm": 11, "image": 12}
        state = dict(broker=9, ports={"image": 12}, owner="image")
        self.assertTrue(session.owned(state, ports, lambda pid: 9 if pid == 12 else 7))
        with (patch.object(session, "listeners", return_value=ports),
              patch.object(session, "current", return_value=state)):
            self.assertEqual(session.probe(), (2, 1, "image"))
        self.assertFalse(session.owned(state, ports, lambda pid: 8))

    def test_live_broker_accepts_second_worker_without_relaunching_first(self):
        import json
        import sys
        from contextlib import nullcontext
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import Mock

        for initial, order in (("start-llm", ["llm", "image"]), ("start-image", ["image", "llm"]),
                               ("start", ["llm", "image"])):
            with self.subTest(initial=initial), TemporaryDirectory() as tmp:
                logs = Path(tmp)
                state = logs / "state.json"
                workers = {}
                broker = Mock(owner=None, budget=None, ready=set(), classes={}, clients={})
                broker.command.return_value.blocks = 1
                broker.wait.side_effect = lambda ready, timeout: self.assertTrue(ready())
                observed = []

                def pump(timeout):
                    live = json.loads(state.read_bytes())
                    observed.append(list(live["ports"]))
                    self.assertLessEqual(len(observed), 2)
                    prefix = "stop-" if len(workers) == 2 else "add-" + order[1] + "-"
                    (logs / (prefix + live["session"])).touch()

                def client(job, **opts):
                    self.assertNotIn(job, workers)
                    self.assertEqual(opts["port"], session.PORTS[job])
                    proc = Mock(pid=21 + len(workers))
                    workers[job] = proc.pid
                    broker.ready.add(job)
                    broker.owner = job
                    result = Mock(proc=proc, context=opts.get("context", 0))
                    result.ready.return_value = "cuda" if job == "image" else True
                    result.http.return_value = (200, [dict(is_processing=False)])
                    result.api.return_value = dict(queue_running=[], queue_pending=[])
                    return result

                broker.pump.side_effect = pump
                inference = SimpleNamespace(gpu_check=Mock(), check_files=Mock(), run=lambda b, fn, *a: fn(*a),
                    Muse=lambda stack, b, **opts: client("llm", **opts),
                    Comfy=lambda stack, b, **opts: client("image", **opts))
                import experiment.residency as residency
                modules = dict(psutil=Mock(), inference=inference, live=Mock(), residency=residency)
                modules["psutil"].Process.return_value.create_time.return_value = 123
                with (patch.dict(sys.modules, modules), patch("builtins.print"),
                      patch.object(residency, "Broker", return_value=broker),
                      patch.object(session, "lock", side_effect=lambda *args: nullcontext()),
                      patch.object(session, "listeners", side_effect=lambda: dict(workers)),
                      patch.object(session, "preflight", return_value=("Ubuntu", "lean", Mock())),
                      patch.object(session, "STATE", state), patch.object(session, "LOGS", logs)):
                    session.serve(initial)
                    self.assertEqual(observed[-1], order)
                    self.assertEqual(observed[0], list(session.STARTS[initial]))
                    self.assertFalse(state.exists())
                    inference.gpu_check.assert_called_once()

    def test_live_context_is_independent_of_next_launch_default(self):
        self.assertEqual(session.context_for("start"), 131072)
        self.assertEqual(session.context_for("start-llm"), 131072)
        self.assertEqual(session.context_for("start-llm-16k"), 16384)
        self.assertEqual(session.context_for("start-16k"), 16384)
        state = dict(ports={"llm": 123}, owner="llm")
        with (patch.object(session, "current", return_value=state),
              patch.object(session, "listeners", return_value=state["ports"]),
              patch.object(session, "basalt_status", return_value="none")):
            self.assertEqual(session.probe(details=True), (1, 0, "llm", 16384, "none", "none"))
            state["context"] = 131072
            self.assertEqual(session.probe(details=True), (1, 0, "llm", 131072, "none", "none"))
