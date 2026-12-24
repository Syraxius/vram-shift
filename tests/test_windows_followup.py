"""Keep the Windows code-review chart tied to a complete, matching handoff."""
import copy
import hashlib
import unittest

from experiment.source_review import source_prompt
from tools.replay_agent_render import (ALPHA5_WINDOWS, SOURCE_DIGEST, capture_480p, release_reviews,
                                       compare_split_control, sampler_diagnostics, windows_followup)
from tools.replay_automatic import records


class WindowsFollowup(unittest.TestCase):
    def setUp(self):
        self.rows = records("muse-followup-4090")

    def test_comparison_groups(self):
        result = windows_followup(self.rows)
        self.assertEqual(result["launches_per_method"], 3)
        for values in result["median"].values():
            self.assertLess(values["first_token_ms"], values["answer_ms"])
            self.assertLess(values["answer_ms"], values["both_ms"])

    def test_released_worker_and_inputs(self):
        self.assertEqual(hashlib.sha256(source_prompt().encode()).hexdigest(), SOURCE_DIGEST)
        reports = release_reviews()
        for name, tokens, repeats in (("queue", 197, 3), ("source", 7223, 3), ("full_size", 7223, 1)):
            self.assertEqual(reports[name]["worker_sha256"], ALPHA5_WINDOWS)
            self.assertEqual(reports[name]["input_tokens"], tokens)
            key = "observations" if name == "full_size" else "launches_per_method"
            self.assertEqual(reports[name][key], repeats)
        self.assertNotIn("median", reports["full_size"])
        self.assertEqual(reports["full_size"]["tracked_mib_before"], 34981)
        with self.assertRaises(ValueError):
            windows_followup(self.rows, release=True)

    def test_diagnostic_does_not_force_batches(self):
        probes = records("alpha5-sampler-4090")
        self.assertEqual(sampler_diagnostics(probes)["automatic"]["split_steps"], [])
        for change in ({"chunks": 1}, {"held_mib": 32}, {"free": 0}, {"step": 8}, {"latent": "0" * 64}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                modified = copy.deepcopy(probes)
                modified[0]["batches"][0].update(change)
                sampler_diagnostics(modified)
        probes[1]["batches"].pop()
        with self.assertRaises(ValueError):
            sampler_diagnostics(probes)

    def test_split_diagnostic_reproduces_inputs_and_outputs(self):
        direct = records("alpha5-sampler-4090")[1]
        split, = records("alpha5-split-4090")
        self.assertEqual(compare_split_control(split, direct),
                         {"matching_inputs": 39, "matching_frames": 33})
        for key, value in (("rgb", "0" * 64), ("split_steps", []), ("library", "native")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                compare_split_control(dict(split, **{key: value}), direct)
        split["batches"][2]["latent"] = "0" * 64
        with self.assertRaises(ValueError):
            compare_split_control(split, direct)

    def test_memory_chart_uses_same_sample_before_and_same_job_after(self):
        rows = records("alpha5-memory-4090")
        trial = records("alpha5-full-4090")[0]
        before, answer, after = capture_480p(rows, trial)
        self.assertEqual(before["video"][0], "active")
        self.assertEqual(answer["llm"][0], "active")
        self.assertEqual(after["video"][1], trial["renders"][1]["turns"][1])
        self.assertGreater(before["llm"][2] + before["video"][2], 24 * 1024)
        with self.assertRaises(ValueError):
            capture_480p(rows[::-1], trial)
        with self.assertRaises(ValueError):
            capture_480p(rows[:rows.index(answer)], trial)
        with self.assertRaises(ValueError):
            capture_480p(rows[:rows.index(after)], trial)
        with self.assertRaises(ValueError):
            capture_480p(rows, dict(trial, library="native"))
        answer["llm"][2] += 1
        with self.assertRaises(ValueError):
            capture_480p(rows, trial)

    def test_source_and_video_are_not_interchangeable(self):
        rows = records("alpha5-source-4090")
        with self.assertRaises(ValueError):
            windows_followup(rows[::-1], release=True)
        rows[2]["agents"]["input_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            windows_followup(rows, release=True, sources=True)
        full = records("alpha5-full-4090")
        full[0]["video"]["length"] = 9
        with self.assertRaises(ValueError):
            windows_followup(full, release=True, sources=True, full_size=True)

    def test_rejects_unmatched_inputs_outputs_and_late_answers(self):
        for i, path, value in (
            (0, ("library",), "native"),
            (1, ("agents", "slot_context"), 2048),
            (0, ("windows_static",), False),
            (1, ("renders", 0, "rgb"), "0" * 64),
            (4, ("renders", 1, "frames"), 8),
            (2, ("agents", "replies", 0, "digest"), "1" * 64),
            (5, ("agents", "in_progress"), False),
            (0, ("agents", "start_ms"), 1000000),
            (4, ("final",), [2, 1]),
            (0, ("renders", 1, "turns"), [2, 2]),
            (2, ("agents", "ms"), 0),
        ):
            with self.subTest(row=i, path=path):
                rows = copy.deepcopy(self.rows)
                item = rows[i]
                for key in path[:-1]:
                    item = item[key]
                item[path[-1]] = value
                with self.assertRaises(ValueError):
                    windows_followup(rows)
        with self.assertRaises(ValueError):
            windows_followup(self.rows[:-1])
