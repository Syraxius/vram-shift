import unittest

from experiment.windows_soak import DAY, COUNT, qualified, workload, verify_turn


class SoakTests(unittest.TestCase):
    def test_needs_time_and_model_transfers(self):
        self.assertEqual([workload(i) for i in range(COUNT)].count("wan"), 100)
        self.assertTrue(qualified(COUNT, 1000, DAY))
        self.assertFalse(qualified(COUNT, 999, DAY))
        self.assertFalse(qualified(COUNT, 1000, DAY - .1))
        self.assertFalse(qualified(2, 1000, DAY))

    def test_original_job_three_physical_returns_and_contiguous_sequence(self):
        events = [dict(event=k, prompt_id="job") for k in ("submitted", "execution_start")]
        events.extend(dict(event="step", value=i, prompt_id="job") for i in (1, 2))
        events.extend(dict(event=k) for k in ("request", "sent", "first_token", "response"))
        events.extend([dict(event="step", value=3, prompt_id="job"),
                       dict(event="execution_success", prompt_id="job"), dict(event="followup")])
        for i, event in enumerate(events):
            event["ms"] = i
        records = [dict(sequence=i+31, kind="restored", row=row, bytes=2**30)
                   for i, row in enumerate(("a", "b", "a"))]
        self.assertEqual(verify_turn(events, records, 30, "a", "b", 3), (33, 3))
        for patch in (dict(bytes=0), dict(sequence=35), dict(row="b"), dict(kind="copied")):
            with self.assertRaises(ValueError):
                verify_turn(events, records[:-1] + [dict(records[-1], **patch)], 30, "a", "b", 3)
        # Even a correct image and a full transfer sequence cannot substitute
        # for a reply that interrupts the render before step three.
        late = [dict(e) for e in events]
        late[7], late[8] = dict(late[8], ms=7), dict(late[7], ms=8)
        with self.assertRaisesRegex(ValueError, "interruption order"):
            verify_turn(late, records, 30, "a", "b", 3)
        for index, change, reason in ((8, dict(value=2), "sampler step"),
                                      (3, dict(ms=0), "timestamps"),
                                      (-2, dict(prompt_id="different-job"), "Changed job")):
            case = events.copy()
            case[index] = dict(case[index], **change)
            with self.assertRaisesRegex(ValueError, reason):
                verify_turn(case, records, 30, "a", "b", 3)
