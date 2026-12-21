import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from experiment.agent_loop import verify_input
from experiment.step_barriers import segment
from tools.check_stack import (
    Refused,
    Trial,
    collect_tokens,
    compare,
    identities,
    select,
    sha,
    transfers,
    validate_graph,
)
from tools.evaluate import comparison, for_platform, verify

ROOT = Path(__file__).resolve().parents[1]


class StackTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(
            revision="v1",
            platform="Linux",
            device=dict(device="fixture", driver="d", total=123, free=120),
            rows=[
                dict(id=name, adapter=name, rank=3 - i, port=8080 + i, status="Stopped", shared=True)
                for i, name in enumerate(("llama", "comfy"))
            ],
        )

    def test_scope_is_explicit_and_isolated(self):
        data = verify()
        for os in ("linux", "windows", "wsl2"):
            view = for_platform(data, os)
            self.assertEqual(set(view["verified_fixture_switches"]), {os})
            self.assertEqual({r["os"] for r in view["profiles"]}, {os})
            self.assertEqual("linux_checkpoint" in view, os == "linux")
            self.assertEqual("wan" in view, os == "windows")
            self.assertEqual(
                view["platform"]["test"], dict(linux="sequential", windows="interrupt", wsl2=None)[os]
            )
        self.assertEqual(for_platform(data, "windows")["windows_repeated"]["observed"], 320)

    def test_preview_reads_status_only(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "manifest.json").write_text('{"revision":"test"}')
            args = SimpleNamespace(
                ctl=Path(d) / "ctl",
                llm="llama",
                comfy="comfy",
                mode="sequential",
                workflow=ROOT / "workflows/qwen.json",
                node="14",
                steps=[2],
            )
            trial = Trial(args, {})
            with patch.object(trial, "ctl", return_value=self.state) as ctl:
                trial.plan()
                ctl.assert_called_once_with("status")
                self.assertEqual(trial.total, 8)

    def test_reject_stale_busy_unmanaged_and_unqualified(self):
        state = self.state
        a, b = state["rows"]

        def check():
            return select(state, "llama", "comfy", "interrupt")

        self.assertRaises(Refused, check)
        b["linux_preempt"] = True
        self.assertEqual(check(), (a, b))
        for target, change in (
            (a, dict(rank=1)),
            (b, dict(status="Port in use")),
            (b, dict(shared=False)),
            (a, dict(instance_id="busy")),
            (state, dict(lab=dict(state="Running"))),
        ):
            with patch.dict(target, change):
                self.assertRaises(Refused, check)
        a.update(pid=123, instance_id="new")
        self.assertRaises(Refused, identities, state, {"llama": ("old", 123)}, "v1")
        self.assertRaises(Refused, identities, state, {"llama": ("new", 123)}, "v2")

    def test_transfers_must_be_new_ordered_and_complete(self):
        turn = [
            dict(kind=k, row=r, mib=12)
            for k, r in [("copied", "b"), ("restored", "a"), ("copied", "a"), ("restored", "b")]
        ]
        self.assertEqual(transfers([], turn[2:3] + turn * 3, "a", "b", 3), 3)
        self.assertEqual(transfers(turn, turn * 2, "a", "b", 1), 1)
        for before, after in (
            (turn, turn),
            (turn, turn[1:]),
            ([], turn[::-1]),
            ([], turn[:-1] + [dict(turn[-1], mib=0)]),
        ):
            self.assertRaises(Refused, transfers, before, after, "a", "b", 1)
        linux = [dict(row="b", action="Saved"), dict(row="a", action="Restored")]
        self.assertEqual(transfers([], linux, "a", "b", 0), 0)

    def test_comparison_rejects_different_outputs_and_controls(self):
        good = dict(
            passed=True,
            mode="native",
            revision="full",
            hardware={},
            node="14",
            graph_sha256="g",
            reply_sha256=["r"],
            frame_sha256=["f"],
            steps=[2],
            cache_prompt=False,
        )
        compare(good, good.copy())
        for key in ("passed", "node", "steps", "protocol", "hardware", "reply_sha256", "frame_sha256"):
            self.assertRaises(Refused, compare, dict(good, **{key: False}), good.copy())

    def test_no_duplicate_or_terminal_milestones(self):
        graph = json.loads((ROOT / "workflows/qwen.json").read_bytes())
        for steps in ([0], [8], [2, 2], [6, 2], []):
            self.assertRaises(Refused, validate_graph, graph, "14", steps)
        for start in range(0, 8, 2):
            part = segment(graph, start, "boundary_00001_.latent" if start else None)
            sampler = part["14"]["inputs"]
            self.assertEqual((sampler["start_at_step"], sampler["end_at_step"]), (start, start + 2))
            self.assertEqual(sampler["add_noise"] == "enable", start == 0)
            self.assertEqual(part["16"]["class_type"] == "SaveImage", start == 6)
            self.assertEqual(part["9"]["class_type"] == "LoadLatent", start != 0)
        self.assertEqual(graph["14"]["class_type"], "KSampler")
        self.assertRaises(Refused, segment, graph, 2, "../unsafe.latent")

    def test_partial_stream_cannot_pass(self):
        line = b'data: {"content":"abc"}\n'
        self.assertRaises(Refused, collect_tokens, io.BytesIO(line))
        _, _, digest = collect_tokens(io.BytesIO(line + b'data: {"stop":true}\n'))
        self.assertEqual(digest, sha(b"abc"))

    def test_reviewed_png_must_be_the_sampler_input(self):
        video = json.loads((ROOT / "workflows/i2v.json").read_bytes())
        with tempfile.TemporaryDirectory() as d:
            image = Path(d) / "still.png"
            image.write_bytes(b"fixture")
            expected = sha(image.read_bytes())
            self.assertEqual(verify_input(video, image, expected), expected)
            self.assertRaises(ValueError, verify_input, video, image, sha(b"changed"))
            del video["9"]["inputs"]["start_image"]
            self.assertRaises(ValueError, verify_input, video, image, expected)

    def test_required_turns_reject_early_continuation_or_different_graph(self):
        folder = ROOT / "evidence/agent-4090"
        runs = {name: json.loads((folder / f"staged-{name}.json").read_bytes())
                for name in ("native", "interrupt", "llama-swap")}
        self.assertEqual(comparison(runs, True)["interrupt"]["total_ms"], 41484)
        for change in ({"submitted_ms": 1}, {"graph_sha256": "other"}):
            with patch.dict(runs["interrupt"]["segments"][1], change):
                self.assertRaises(ValueError, comparison, runs, True)

    def test_deferred_total_includes_the_final_reply(self):
        folder = ROOT / "evidence/agent-4090"
        runs = {name: json.loads((folder / f"{name}.json").read_bytes())
                for name in ("native", "interrupt", "llama-swap")}
        stats = comparison(runs, False)
        self.assertEqual(stats["native"]["total_ms"], 21375)
        self.assertGreater(stats["native"]["total_ms"], stats["native"]["render_ms"])
        self.assertEqual(stats["interrupt"]["total_ms"], stats["interrupt"]["render_ms"])
        runs["native"]["requests"][0]["before_finish"] = True
        self.assertRaises(ValueError, comparison, runs, False)
