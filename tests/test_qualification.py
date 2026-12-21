import json
from pathlib import Path
import tempfile
import unittest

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


class EvidenceTests(unittest.TestCase):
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
