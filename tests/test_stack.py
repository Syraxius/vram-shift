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
    check_pair,
    collect_tokens,
    compare,
    identities,
    linux_trace,
    pressure_trace,
    select,
    sha,
    transfers,
    validate_graph,
)
from tools.evaluate import comparison, for_platform, linux_interrupt, stream_results, verify, word_results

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

    def test_windows_renderer_may_be_idle_only_before_sampling(self):
        state = self.state
        state.update(platform="Windows", adaptive={"mode": "concurrent"})
        llm, renderer = state["rows"]
        llm.update(owner=True)
        renderer.update(owner=False, status="Idle", tracked_mib=0, parked_mib=0)
        check_pair(state, "llama", "comfy", starting=True)
        with self.assertRaises(Refused):
            check_pair(state, "llama", "comfy")
        for obj, field, value in [
            (state, "platform", "Linux"), (state["adaptive"], "mode", "exclusive"),
            (llm, "owner", False), (renderer, "status", "Parked"),
            (renderer, "tracked_mib", None), (renderer, "parked_mib", 1),
        ]:
            with self.subTest(field=field):
                old, obj[field] = obj[field], value
                with self.assertRaises(Refused):
                    check_pair(state, "llama", "comfy", starting=True)
                obj[field] = old
        renderer.update(owner=True, status="Resident", tracked_mib=3072)
        check_pair(state, "llama", "comfy")
        renderer["id"] = "different"
        with self.assertRaises(Refused):
            check_pair(state, "llama", "comfy")

    def test_scope_is_explicit_and_isolated(self):
        data = verify()
        for os in ("linux", "windows", "wsl2"):
            view = for_platform(data, os)
            self.assertEqual(set(view["verified_fixture_switches"]), {os})
            self.assertEqual({r["os"] for r in view["profiles"]}, {os})
            self.assertEqual("linux_checkpoint" in view, os == "linux")
            self.assertEqual("windows_matrix_d433ab5" in view, os == "windows")
            self.assertEqual("automatic" in view, os != "wsl2")
            self.assertEqual("agent_video" in view.get("automatic", {}), os == "linux")
            if os == "linux":
                wide = view["automatic"]["agent_video"]["context_per_slot_8192"]
                self.assertEqual(wide["automatic"]["matched_direct_solo_of_8"], 8)
                self.assertEqual(wide["direct"]["status"], "failed_before_sampling")
                self.assertNotIn("mean_both_jobs_ms", wide["direct"])
            self.assertEqual("images" in view.get("alpha4", {}), os == "windows")
            self.assertEqual("wan" in view.get("alpha4", {}), os == "linux")
            self.assertEqual("wan" in view, os == "windows")
            self.assertEqual("unified_memory" in view, os != "wsl2")
            self.assertEqual("windows_after" in view.get("unified_memory", {}), os == "windows")
            self.assertEqual("video_direct" in view.get("unified_memory", {}), os == "linux")
            self.assertEqual("linux_interrupt" in view, os == "linux")
            if os == "linux":
                self.assertEqual(sum(v["round_trips"] for v in view["linux_interrupt"].values()), 12)
            self.assertEqual(
                view["platform"]["test"], dict(linux="sequential", windows="interrupt", wsl2=None)[os]
            )
        self.assertEqual(for_platform(data, "windows")["windows_repeated"]["observed"], 320)

    def test_concurrent_baseline_requires_two_standalone_servers(self):
        for row in self.state["rows"]:
            with self.assertRaises(Refused):
                select(self.state, "llama", "comfy", "concurrent")
            row["shared"] = False
        self.assertEqual(select(self.state, "llama", "comfy", "concurrent"), tuple(self.state["rows"]))
        with self.assertRaises(Refused):
            select(self.state, "llama", "comfy", "interrupt")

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

    def test_pressure_release_requires_a_complete_handoff(self):
        state = dict(mode="exclusive", low_samples=2)
        events = [dict(row=k, action=a) for k, a in (
            ("q", "Saved"), ("img", "Saved"), ("q", "Restored"),
            ("q", "Saved"), ("img", "Restored"))]
        self.assertEqual(pressure_trace([], events, "q", "img", state), 1)
        for broken in ([], events[:-1], events[1:], events[::-1], events + events):
            with self.assertRaises(Refused):
                pressure_trace([], broken, "q", "img", state)
        with self.assertRaises(Refused):
            pressure_trace([], events, "q", "img", dict(mode="concurrent", low_samples=0))

    def test_transfers_must_be_new_ordered_and_complete(self):
        turn = [
            dict(kind=k, row=r, mib=12)
            for k, r in [("copied", "b"), ("restored", "a"), ("copied", "a"), ("restored", "b")]
        ]
        self.assertEqual(transfers([], turn[2:3] + turn * 3, "a", "b", 3), 3)
        self.assertEqual(transfers(turn, turn * 2, "a", "b", 1), 1)
        reused = [dict(e, mib=0, bytes=0, logical_bytes=65536) for e in turn]
        self.assertEqual(transfers([], reused, "a", "b", 1), 1)
        for before, after in (
            (turn, turn),
            (turn, turn[1:]),
            ([], turn[::-1]),
            ([], turn[:-1] + [dict(turn[-1], mib=0)]),
        ):
            self.assertRaises(Refused, transfers, before, after, "a", "b", 1)
        linux = [dict(row="b", action="Saved"), dict(row="a", action="Restored")]
        self.assertEqual(transfers([], linux, "a", "b", 0), 0)

    def test_transfer_window_must_keep_a_contiguous_anchor(self):
        old = [dict(sequence=i, action="Started", row="a") for i in range(1, 33)]
        turn = [dict(row=r, action=k, sequence=i, ms=1)
                for i, (r,k) in enumerate([("b","Saved"),("a","Restored"),
                                           ("a","Saved"),("b","Restored")],33)]
        recent = old[4:] + turn
        self.assertEqual(len(linux_trace(old, recent, "a", "b", 1)), 4)
        for bad in (turn, recent[:8] + recent[9:], recent[:-1] + turn[2:3],
                    [old[4] | {"row":"other"}] + recent[1:],
                    recent[:-1] + [turn[-1] | {"sequence":None}]):
            self.assertRaises(Refused, linux_trace, old, bad, "a","b",1)

    def test_linux_trace_keeps_only_this_job_and_no_identifiers(self):
        old = [dict(row="old", action="Started", ms=17)]
        turn = [
            dict(row=row, action=action, ms=99, epoch=1)
            for row, action in (("video", "Saved"), ("local", "Restored"),
                                ("local", "Saved"), ("video", "Restored"))
        ]
        trace = linux_trace(old, old + turn, "local", "video", 1)
        self.assertEqual(trace[0], dict(role="renderer", action="Saved", ms=99))
        self.assertEqual(trace[1], dict(role="llm", action="Restored", ms=99))
        hybrid = [e | {"managed_memory": e["row"] == "local"} for e in turn]
        self.assertTrue(linux_trace([], hybrid, "local", "video", 1)[1]["managed_memory"])
        hybrid[2]["managed_memory"] = False
        self.assertRaises(Refused, linux_trace, [], hybrid, "local", "video", 1)
        for bad in ([*turn, old[0]], turn[1:], [dict(turn[0], ms=None), *turn[1:]]):
            self.assertRaises(Refused, linux_trace, old, old + bad, "local", "video", 1)

    def test_linux_replay_rejects_missing_resume_late_reply_and_changed_pixels(self):
        folder = ROOT / "evidence/linux-interrupt-4070"
        runs = [json.loads((folder / f"wan-{i}.json").read_bytes()) for i in range(3)]
        trial = runs[1]
        args = (runs, "wan-4070.json", [5, 20, 35], 9)
        self.assertEqual(linux_interrupt(*args)["round_trips"], 6)
        pressure = json.loads((folder / "wan-pressure.json").read_bytes())
        for bad in (dict(stop="ok"), dict(sentinel=False), dict(free=pressure["pressure"]["initial"])):
            with patch.dict(pressure["pressure"], bad):
                self.assertRaises(ValueError, linux_interrupt, *args, pressure=pressure)
        for target, change in (
            (trial, dict(checkpoints=trial["checkpoints"][:-1])),
            (trial["checkpoints"][3], dict(role="llm")),
            (trial, dict(same_instances=False)),
            (trial, dict(frame_sha256=["0" * 64] * 9)),
            (trial["requests"][0], dict(completion_ms=trial["render_ms"])),
            (runs[0], dict(total_ms=runs[0]["render_ms"])),
            (runs[0], dict(cleanup_complete=False)),
        ):
            with patch.dict(target, change):
                self.assertRaises(ValueError, linux_interrupt, *args)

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

    def test_first_token_uses_the_same_precise_clock_as_completion(self):
        stream = io.BytesIO(b'data: {"content":"a"}\ndata: {"content":"b","stop":true}\n')
        with patch("tools.check_stack.time.perf_counter", side_effect=[0.0, 0.007]):
            self.assertEqual(collect_tokens(stream), (0.0, 0.007, sha(b"ab")))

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

    def test_stream_pairs_preserve_protocol_and_integrity_mode(self):
        archive = json.loads((ROOT / "evidence/windows-stream-4090.json").read_bytes())
        stats = stream_results(archive)
        self.assertEqual(stats["staged-strict"]["mean_ms"], 41024)
        self.assertEqual(stats["staged-proxy"]["mean_ms"], 88702.5)
        runs = archive["runs"]
        for row, change in (
            (runs["staged-strict2"], {"frame_sha256": runs["strict"]["frame_sha256"]}),
            (runs["staged-proxy2"]["segments"][1], {"submitted_ms": 0}),
            (runs["stream2"], {"transfer": runs["strict"]["transfer"]}),
            (runs["strict"]["transfer_bytes"][2], {"gpu_checked_bytes": 1}),
            (runs["disk"]["transfer_bytes"][2], {"file_bytes": 0}),
            (runs["control"], {"total_ms": 1}),
        ):
            with patch.dict(row, change):
                self.assertRaises(ValueError, stream_results, archive)

    def test_word_checks_against_matching_build_controls(self):
        archive = json.loads((ROOT / "evidence/windows-word-check-4090.json").read_bytes())
        old = json.loads((ROOT / "evidence/windows-stream-4090.json").read_bytes())["runs"]
        runs = archive["runs"]
        stats = word_results(archive, old)
        self.assertEqual(stats["staged-new"]["mean_ms"], 29175.75)
        self.assertEqual(stats["new"]["mean_ms"], 28438)
        self.assertEqual(stats["new"]["mean_wait_ms"], [3414, 1929.5, 1907])
        self.assertEqual(stats["control"]["wait_ms"], [7625, 7156, 6687])
        self.assertEqual(stats["control"]["remaining_render_ms"], [2531, 1828, 1140])
        for mode in ("ram", "disk"):
            event = archive["paired_change"][mode]
            self.assertEqual(event["bytes"], 2 << 20)
            self.assertEqual(event["logical_bytes"] - event["unchanged_bytes"], 2 << 20)
        for target, change in (
            (runs["staged-new4"], {"matches_control": False}),
            (runs["new1"]["transfer_bytes"][2], {"gpu_checked_bytes": 1}),
            (runs["new2"], {"total_ms": 1}),
            (runs["control"], {"frame_sha256": ["other"]}),
            (runs["control"], {"render_ms": runs["control"]["requests"][-1]["sent_ms"]}),
            (runs["control"]["transfer_bytes"][-1], {"readback_bytes": 0}),
            (runs["staged-native"]["segments"][0], {"graph_sha256": "other"}),
            (archive, {"order": archive["order"][:-1]}),
        ):
            with patch.dict(target, change):
                self.assertRaises(ValueError, word_results, archive, old)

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
