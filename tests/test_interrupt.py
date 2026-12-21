"""An interrupted job must resume and finish. Two idle restores alone cannot pass."""
from copy import deepcopy
import unittest

from experiment.interrupt_evidence import diff_rgba, sampler_step, validate


class InterruptTests(unittest.TestCase):
    def test_progress_is_bound_to_the_sampler_and_prompt(self):
        good = dict(prompt_id="job", node="14", value=2, max=8)
        self.assertEqual(sampler_step(dict(type="progress", data=good), "job", 8), 2)
        for change in (dict(node="5"), dict(prompt_id="other"), dict(max=10)):
            msg = dict(type="progress", data=good | change)
            self.assertIsNone(sampler_step(msg, "job", 8))
        for value in (True, -1, 0, 9, "2"):
            with self.assertRaises(ValueError):
                sampler_step(dict(type="progress", data=good | dict(value=value)), "job", 8)

    def test_comparison_includes_transparency_and_counts_pixels_once(self):
        data = bytes([1, 2, 3, 250] * 2)
        self.assertEqual(diff_rgba(data, data)["changed_pixels"], 0)
        self.assertEqual(diff_rgba(data, data[:-1] + bytes([251]))["changed_pixels"], 1)
        self.assertEqual(diff_rgba(data, bytes([1, 2, 3, 251, 4, 5, 6, 250])),
                         dict(pixels=2, changed_pixels=2, max_channel_error=3,
                              mean_absolute_channel_error=10 / 8))
        for invalid in ((b"", b""), (data, data[:4]), (data[:3], data[:3])):
            with self.assertRaises(ValueError):
                diff_rgba(*invalid)

    def sample(self, managed):
        events = []

        def add(event, **fields):
            events.append(dict(event=event, ms=len(events), **fields))

        add("submitted", prompt_id="A")
        add("execution_start", prompt_id="A")
        for step in range(1, 9):
            add("step", value=step, prompt_id="A")
            if step == 2 and managed:
                add("request")
                add("need", job="llm", epoch=2)
                add("drained", job="image", epoch=2)
                add("need", job="image", epoch=2)
                add("parked", job="image", epoch=2, saved_bytes=16 << 30)
                add("queue_check", running=["A"], pending=[])
                add("restored", job="llm", epoch=3, saved_bytes=15 << 30)
                add("opened", job="llm", epoch=3)
                add("response", tokens=24)
                add("drained", job="llm", epoch=3)
                add("restored", job="image", epoch=4, saved_bytes=16 << 30)
                add("opened", job="image", epoch=4)
        add("execution_success", prompt_id="A")
        return dict(prompt_id="A", events=events, owners=["llm", "image", "llm", "image"],
                    restores=2, bytes_verified=31 << 30)

    def test_solo_and_automatic_resume(self):
        validate(self.sample(False), managed=False)
        validate(self.sample(True), managed=True)

    def test_step_three_must_follow_restore_even_with_a_coarse_clock(self):
        trace = self.sample(True)
        events = trace["events"]
        for e in events:
            e["ms"] = 0
        validate(trace, managed=True)
        i = next(i for i, e in enumerate(events) if e.get("value") == 3)
        events[i - 1], events[i] = events[i], events[i - 1]
        with self.assertRaises(ValueError):
            validate(trace, managed=True)

    def test_rejects_idle_switch_foreign_job_manual_grant_or_repeat(self):
        trace = self.sample(True)
        for event, fields in (("queue_check", dict(running=["B"])), ("step", dict(value=2)),
                              ("response", dict(tokens=0)), ("request", dict(ms=100)),
                              ("execution_success", dict(prompt_id="B")),
                              ("restored", dict(saved_bytes=0))):
            run = deepcopy(trace)
            next(e for e in run["events"] if e["event"] == event).update(fields)
            with self.subTest(event=event), self.assertRaises(ValueError):
                validate(run, managed=True)
        trace["events"].append(trace["events"][0])
        with self.assertRaises(ValueError):
            validate(trace, managed=True)
        trace["events"].pop()
        trace["events"] = [e for e in trace["events"] if not (
            e["event"] == "need" and e["job"] == "image")]
        with self.assertRaises(ValueError):
            validate(trace, managed=True)
