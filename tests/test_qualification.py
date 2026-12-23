import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch

from experiment.interrupt_evidence import validate
from experiment.qualification import MODES, check_three_way, check_trial, check_transfers, compare, replay

ROOT = Path(__file__).resolve().parents[1]


def trial(mode, trial=0):
    events = []
    def add(ms, event, **fields):
        events.append(dict(ms=ms, event=event, **fields))
    add(0, "submitted", prompt_id="one")
    add(1, "execution_start")
    add(2, "step", value=1)
    add(3, "step", value=2)
    if mode in ("interrupt", "deferred"):
        t = 4 if mode == "interrupt" else 32
        add(3, "request")
        add(t, "sent")
        add(t + 2, "first_token")
        add(t + 3, "response")
        add(40, "followup")
    if mode == "interrupt":
        add(4, "queue_check", running=["one"], pending=[])
        for job, time, epoch in [("llm", 5, 3), ("image", 8, 4)]:
            add(time, "restored", job=job, epoch=epoch, saved_bytes=42)
            add(time, "opened", job=job, epoch=epoch)
    add(10, "step", value=3)
    add(31, "execution_success")
    return dict(steps=3, manifest="A", workload="qwen", mode=mode, trial=trial, order="llm-image",
                context=16384, pids=[111], final_pids=[111], pixels_sha256="a", reply_digest="b",
                events=sorted(events, key=lambda e:e["ms"]))


class GateSmokeTests(unittest.TestCase):
    def test_snapshot_retries_only_transient_access_denials(self):
        read = runpy.run_path(str(ROOT / "packaging/gate_smoke.py"))["read_snapshot"]
        state = Mock()
        with patch("time.sleep") as sleep:
            state.read_bytes.side_effect = [PermissionError(), b'{"owner":"second"}']
            self.assertEqual(read(state), {"owner": "second"})
            sleep.assert_called_once_with(.02)
            sleep.reset_mock()
            state.read_bytes.side_effect = PermissionError()
            self.assertRaises(PermissionError, read, state)
            self.assertEqual(sleep.call_count, 5)
            sleep.reset_mock()
            state.read_bytes.side_effect = [b'{"owner":']
            self.assertRaises(json.JSONDecodeError, read, state)
            state.read_bytes.side_effect = FileNotFoundError()
            self.assertRaises(FileNotFoundError, read, state)
            sleep.assert_not_called()


class GateRequestTests(unittest.TestCase):
    def test_windows_writer_may_still_hold_the_marker(self):
        consume = runpy.run_path(str(ROOT / "packaging/gate_smoke.py"))["consume_request"]
        marker = Mock()
        marker.unlink.side_effect = [FileNotFoundError(), PermissionError(), None, FileNotFoundError()]
        self.assertEqual([consume(marker) for _ in range(4)], [False, False, True, False])
        marker.unlink.side_effect = OSError("unexpected")
        with self.assertRaisesRegex(OSError, "unexpected"):
            consume(marker)


class EvidenceTests(unittest.TestCase):
    def test_file_backing_results_and_changed_tile(self):
        archive = json.loads((ROOT / "evidence/windows-file-4090.json").read_bytes())
        control, *runs = archive["stack"]
        self.assertTrue(control["passed"] and not control["backing"])
        self.assertEqual([t["kit"] for t in runs], [0,0,1,1])
        # The README reports file coverage on the first park in the wider exact run.
        first = next(e for e in runs[2]["transfer_bytes"] if e["role"] == "llm" and e["kind"] == "copied")
        self.assertEqual((first["file_bytes"], first["logical_bytes"]), (14_237_564_928, 18_428_015_360))
        for t in runs:
            self.assertTrue(t["passed"] and t["backing"] and t["matches_control"])
            self.assertTrue(t["same_instances"] and t["cleanup_complete"])
            self.assertEqual(t["round_trips"], 3)
            for k in ("hardware", "graph_sha256", "frame_sha256", "reply_sha256", "warmup_sha256"):
                self.assertEqual(t[k], control[k])
            events = [e for e in t["transfer_bytes"] if e["role"] == "llm"]
            self.assertEqual([e["kind"] for e in events], ["copied", "restored"] * 3 + ["copied"])
            for e in events:
                self.assertGreater(e["file_bytes"], 0)
                self.assertEqual(e["file_bytes"] % (2 << 20), 0)
                self.assertLessEqual(e["file_bytes"], e["logical_bytes"])
            for save, load in zip(events[::2],events[1::2]):
                self.assertEqual(save["file_bytes"],load["file_bytes"])
        for smoke in archive["changes"]:
            self.assertEqual(smoke["returned"]["file_bytes"], 2 << 20)
            self.assertEqual(smoke["changed"]["bytes"], (4 << 20) + 65539)
            self.assertEqual(smoke["clean"]["bytes"], 0)

    def test_transfer_modes_against_exact_output(self):
        archive = json.loads((ROOT / "evidence/windows-tiles-4090.json").read_bytes())
        self.assertEqual(len(archive["kits"]), 2)
        for kit in archive["kits"]:
            for value in kit.values():
                self.assertRegex(value, "^[a-f0-9]{64}$")
        control, *runs = archive["stack"]
        self.assertTrue(control["passed"] and control["mode"] == "sequential")
        all_options = "split,zero,gpu-check,delta,overlap"
        self.assertEqual([t["options"] for t in runs], [
            "inspect", "", "zero", "gpu-check", "delta", "split", "overlap",
            all_options, all_options, "zero", "",
        ])
        for t in runs:
            self.assertTrue(t["passed"] and t["matches_control"] and t["cleanup_complete"] and t["same_instances"])
            for k in ("graph_sha256", "hardware", "frame_sha256", "reply_sha256", "warmup_sha256"):
                self.assertEqual(t[k], control[k])
            self.assertEqual([q["step"] for q in t["requests"] if q["before_finish"]], [2, 4, 6])
            events = t["transfer_bytes"]
            turn = [("renderer","copied"), ("llm","restored"), ("llm","copied"), ("renderer","restored")]
            self.assertEqual([(e["role"], e["kind"]) for e in events], [("llm","copied")] + turn * 3)
            for e in events:
                n = e["logical_bytes"]
                self.assertGreater(n, 0)
                self.assertLessEqual(e["bytes"] + e["fill_bytes"], n)
                if e["kind"] == "copied":
                    self.assertLessEqual(e["delta_bytes"], e["unchanged_bytes"])
                    self.assertLessEqual(e["unchanged_bytes"], e["compared_bytes"])
                    self.assertLessEqual(e["compared_bytes"], n)
                    self.assertLessEqual(e["bytes"] + e["fill_bytes"] + e["delta_bytes"], n)
                else:
                    self.assertEqual(e["bytes"] + e["fill_bytes"], n)
                    self.assertEqual(e["gpu_checked_bytes"] + e["readback_bytes"], n)
                    self.assertLessEqual(e["preloaded_bytes"], n)
            for flag, metric in [("zero","fill_bytes"), ("delta","delta_bytes"),
                                 ("gpu-check","gpu_checked_bytes"), ("overlap","preloaded_bytes")]:
                self.assertEqual(any(e.get(metric) for e in events), flag in t["options"])
        changes = archive["changes"]
        self.assertEqual(changes["clean"]["bytes"], 0)
        self.assertEqual(changes["changed"]["bytes"], (4 << 20) + 65539)
        self.assertEqual(changes["returned"]["gpu_checked_bytes"], (192 << 20) + 65539)

    def test_adaptive_windows_runs(self):
        archive = json.loads((ROOT / "evidence/windows-adaptive-4090.json").read_bytes())
        baseline, *runs = archive["stack"]
        self.assertEqual(baseline["mode"], "sequential")
        self.assertEqual([row["revision"] for row in runs], [
            "2880aff-adaptive", "2880aff-probe64", "2880aff-probe64", "2880aff-adaptive"])
        for row in archive["stack"]:
            self.assertNotIn("prompt_id", row)
            self.assertTrue(row["passed"] and row["same_instances"] and row["cleanup_complete"])
            for key in ("hardware", "node", "graph_sha256", "frame_sha256", "warmup_sha256", "reply_sha256"):
                self.assertEqual(row[key], baseline[key])
            self.assertEqual([r["step"] for r in row["requests"]], [2, 4, 6])
            self.assertEqual(row["round_trips"], 3 if row["mode"] == "interrupt" else 0)
            for request in row["requests"]:
                self.assertEqual(request["before_finish"], row["mode"] == "interrupt")
                self.assertLessEqual(request["first_token_ms"], request["completion_ms"])
        b = archive["basalt"]
        self.assertTrue(b["passed"] and b["same_instances"] and b["first"] == b["second"])
        self.assertEqual((b["grants"], b["retries"], b["restored_rows"]), (4, 0, ["tensor"]))
        self.assertEqual(b["kept_bytes_on_return"]["model"], 3701473280)
        self.assertEqual(len(archive["layers"]), 2)
        for group in archive["layers"]:
            self.assertEqual(group["staged_mib"], 144)
            self.assertEqual([r["mode"] for r in group["rounds"]],
                             ["ordinary", "rewrite"] + ["layers", "ordinary", "ordinary", "layers"] * 2)
            for r in group["rounds"]:
                self.assertEqual(r["reused_mib"], 192 if r["mode"] == "rewrite" else 256)
                self.assertGreater(r["first_ms"], 0)
                if r["mode"] == "layers":
                    self.assertEqual(r["pending"][0], 3)
                    self.assertEqual(r["pending"][-1], 0)

    def test_windows_safe_handoff_replay(self):
        archive = ROOT / "evidence/windows-safe-handoff-4090.jsonl"
        rows = [json.loads(line) for line in archive.read_bytes().splitlines()]
        self.assertEqual([row["probe_ms"] for row in rows], [0, 8, 64, 64])
        self.assertEqual({row["order"] for row in rows[2:]}, {"llm-image", "image-llm"})
        self.assertEqual(rows[2]["worker_sha256"], rows[3]["worker_sha256"])
        for field in ("pixels_sha256", "reply_digest", "token_digest"):
            self.assertEqual(len({row[field] for row in rows}), 1)
        for row in rows:
            check_transfers(row)
            if row["probe_ms"] < 64:
                with self.assertRaisesRegex(ValueError, "missed interruption window"):
                    check_trial(row)
            else:
                self.assertNotIn("failure", row)
                self.assertEqual(check_trial(row), row["metrics"])

    def test_token_ids_must_also_match(self):
        samples = [trial(mode) for mode in MODES]
        samples[2]["token_digest"] = "one"
        samples[3]["token_digest"] = "two"
        with self.assertRaisesRegex(ValueError, "Token mismatch"):
            compare(samples)
        samples[3]["baseline_tokens"] = "one"
        with self.assertRaisesRegex(ValueError, "Standalone token mismatch"):
            check_trial(samples[3])

    def test_three_process_handoff(self):
        row = json.loads((ROOT / "evidence/three-way-4090.json").read_bytes())
        self.assertEqual(check_three_way(row) >> 20, 47980)
        for bad in (dict(final_pids={}), dict(events=[e for e in row["events"] if
                    e["event"] != "queue_check" or e["job"] != "video"]),
                    dict(events=[e for e in row["events"] if e["event"] != "response"])):
            with self.assertRaises(ValueError):
                check_three_way(row | bad)
        with self.assertRaises(ValueError):
            check_three_way(json.loads((ROOT / "evidence/three-way-late-4090.json").read_bytes()))

    def test_original_pair(self):
        data = json.loads((ROOT / "evidence/interruption-4090.json").read_bytes())
        for key in ("solo", "managed"):
            validate(data[key], managed=key == "managed")
        self.assertEqual(data["solo"]["rgba_sha256"], data["managed"]["rgba_sha256"])
        self.assertEqual(data["comparison"]["changed_pixels"], 0)

    def test_archived_transfer_replay_rejects_tampering(self):
        group = ROOT / "evidence/windows/qwen-16k"
        runs = replay(group)
        self.assertEqual({g["group"][-1] for g in runs}, {"llm-image", "image-llm"})
        self.assertTrue(all(g["n"] == 1 and not g["timing_pass"] for g in runs))
        data = (group / "observations.jsonl").read_text().splitlines()
        original = next(line for line in data if json.loads(line)["mode"] == "interrupt")
        for broken in ("copied", "opened", "restored", "parked", "drained"):
            row = json.loads(original)
            e = next(e for e in row["events"] if e["event"] == broken)
            e["epoch"] += 1
            with self.assertRaises(ValueError):
                check_transfers(row)
        row = json.loads(original)
        with self.assertRaises(ValueError):
            check_transfers(row | {"restored_bytes": 0})
        with self.assertRaises(ValueError):
            check_transfers(row | {"events": [e for e in row["events"] if e["event"] != "copied"]})

    def test_lease_window_contains_inference(self):
        for label, wrong_time in (("queue_check", 6), ("restored", 6), ("first_token", 4), ("response", 9)):
            row = trial("interrupt")
            next(e for e in row["events"] if e["event"] == label)["ms"] = wrong_time
            row["events"].sort(key=lambda e:e["ms"])
            with self.assertRaises(ValueError):
                check_trial(row)

    def test_archived_manifests_and_llm_controls_are_checked(self):
        source = ROOT / "evidence/windows/qwen-131k"
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            for file in ("inputs.json", "observations.jsonl", "controls.json"):
                (folder / file).write_bytes((source / file).read_bytes())
            self.assertEqual(len(replay(folder)), 2)
            controls = json.loads((source / "controls.json").read_bytes())
            controls["solo"]["reply_digest"] = "other"
            (folder / "controls.json").write_text(json.dumps(controls))
            with self.assertRaisesRegex(ValueError, "LLM-only"):
                replay(folder)
            meta = json.loads((source / "inputs.json").read_bytes())
            meta["sha256"]["qwen.json"] = "other graph"
            (folder / "inputs.json").write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, "workflow"):
                replay(folder)

    def test_pilot_thresholds(self):
        rows = [trial(mode, i) for i in range(10) for mode in MODES]
        self.assertTrue(compare(rows)[0]["timing_pass"])
        self.assertFalse(compare(rows[:4])[0]["timing_pass"])
        for row in rows:
            if row["mode"] == "managed":
                row["events"][-1]["ms"] = 33
        self.assertFalse(compare(rows)[0]["timing_pass"])

    def test_failures_or_incomplete_samples_cannot_pass(self):
        rows = [trial(mode) for mode in MODES]
        for change in ({"pixels_sha256": "x"}, {"final_pids": [222]}, {"failure": "Timeout"},
                       {"reply_digest": "c"}, {"order":"image-llm"}, {"manifest": "B"}):
            with self.assertRaises(ValueError):
                compare(rows[:-1] + [rows[-1] | change])
        with self.assertRaises(ValueError):
            compare(rows + rows)
        with self.assertRaises(ValueError):
            compare(rows[:-1])

    def test_131k_needs_actual_long_context(self):
        row = trial("interrupt") | dict(context=131072, prompt_tokens=65000, cached=10)
        with self.assertRaises(ValueError):
            check_trial(row)
        row["cached"] = 64000
        self.assertEqual(check_trial(row)["ttft_ms"], 3)
        for invalid in (dict(cached=65537), dict(baseline_digest="other"), dict(pixels_sha256=""),
                        dict(pids={"image":1}, final_pids={"image":1})):
            with self.assertRaises(ValueError):
                check_trial(row | invalid)
        for required in ("first_token", "step", "followup", "queue_check", "restored", "opened"):
            with self.assertRaises(ValueError):
                check_trial(row | dict(events=[e for e in row["events"] if e["event"] != required]))

    def test_pinned_graph_inputs(self):
        for workload in ("qwen", "wan"):
            graph = json.loads((ROOT / f"workflows/{workload}.json").read_bytes())
            manifest = json.loads((ROOT / f"workflows/{workload}-models.json").read_bytes())
            files = [f[0] for f in manifest["files"]] if workload == "wan" else [f["path"] for f in manifest]
            inputs = {a for node in graph.values() for a in node["inputs"].values()
                      if isinstance(a, str) and a.endswith(".safetensors")}
            self.assertEqual(inputs, {Path(f).name for f in files})
            self.assertEqual(graph["14"]["class_type"], "KSampler")
            self.assertEqual(graph["16"]["class_type"], "SaveImage")
            self.assertTrue(graph["16"]["inputs"]["filename_prefix"].startswith("nvsb/"))

    def test_offline_evidence_index(self):
        from tools.evaluate import verify
        report = verify()
        self.assertEqual(report["verified_fixture_switches"]["windows"], 1001)
        self.assertEqual(report["verified_fixture_switches"]["wsl2"], 1004)
        self.assertEqual(report["verified_fixture_switches"]["linux"], 1004)
        self.assertEqual(report["linux_checkpoint"]["bytes"], 27 << 30)
        self.assertFalse(report["linux_checkpoint"]["completed_24h"])
        self.assertEqual(report["synthetic_restore_16gib"]["bounded"]["n"], 3)
        self.assertTrue(report["wan"]["managed_pixels_match"])
        self.assertFalse(report["wan"]["solo_pixels_match"])
        self.assertTrue(report["wan"]["external_pressure_match"])
        self.assertEqual(report["windows_checks"]["deepseek_comfy_verified_bytes"], 47541233244)
        self.assertEqual(report["windows_checks"]["tray_cached_tokens"], 65538)
        self.assertEqual(len(report["windows_pilot"]), 5)
        pageable, = replay(ROOT / "evidence/windows/pageable-qwen")
        self.assertIn(pageable, report["windows_pilot"])
        self.assertEqual(pageable["ttft_saved_ms"], 3047)
        self.assertFalse(pageable["timing_pass"])
        self.assertEqual(report["wan"]["short_context_replay"]["split_steps"], [18])
        self.assertEqual(report["wan"]["pageable_131k"]["ttft_ms"], 4984)
        with self.assertRaisesRegex(ValueError, "Different pixels"):
            replay(ROOT / "evidence/wan-4090")
        self.assertFalse(report["production_ready"])
