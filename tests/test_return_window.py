import json
import unittest

from tools.replay_return_window import CANDIDATE, FINAL, alpha6_results, both_stages, read, replay


class ReturnWindowEvidence(unittest.TestCase):
    def test_headroom_comparison_cannot_mix_pressures_or_workers(self):
        from tools.replay_return_window import PRESSURE, pressure_results

        rows = [json.loads(line) for line in PRESSURE.read_text().splitlines()]
        self.assertEqual(len(pressure_results(rows)), 4)
        for field, value in (("pressure_mib", 0), ("library", rows[1]["library"]),
                             ("answer_sha256", ["0"*64]*2), ("pair", 2)):
            changed = [dict(rows[0], **{field: value}), *rows[1:]]
            with self.subTest(field=field), self.assertRaises(ValueError):
                pressure_results(changed)

    def test_same_work_in_reversed_orders(self):
        results = both_stages()["initial"]
        self.assertEqual(set(results), {"muse", "big", "video", "long"})
        for times in results.values():
            self.assertEqual(set(times), {"direct", "high"})

    def test_reject_wrong_worker_lost_turn_and_unmatched_baseline(self):
        for field, value in (("library", "native"), ("turns", []),
                             ("turns", [[50, "active", "parked"]]),
                             ("step", 1), ("tokens", [1]*128),
                             ("first", 1), ("both", 1), ("gap", 1), ("sequence", 1),
                             ("image_sha256", ["0"*64]*2), ("answer_sha256", ["1"*64]*2)):
            rows = read()
            next(r for r in rows if r["mode"] == "high")[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                replay(rows)
        rows = read()
        rows[0]["driver"][1]["injected"] = True
        with self.assertRaises(ValueError):
            replay(rows)

    def test_revised_worker_cannot_use_the_old_measurement(self):
        data = read(True)
        data[0] = read()[1]
        with self.assertRaisesRegex(ValueError, "unexpected worker"):
            replay(data, True)

    def test_release_evidence_includes_all_pairs_and_the_final_worker(self):
        rows = [json.loads(line) for line in FINAL.read_text().splitlines()]
        self.assertEqual(len(rows), 20)
        summary = alpha6_results(rows, final=True)
        self.assertEqual(set(summary), {"muse", "big", "video", "long"})
        with self.assertRaisesRegex(ValueError, "pair order"):
            alpha6_results(rows[:-2], final=True)
        # Even if the input, tokens and pixels agree, no prior worker may stand in.
        rows[1] = json.loads(CANDIDATE.read_text().splitlines()[1])
        with self.assertRaisesRegex(ValueError, "unexpected worker"):
            alpha6_results(rows, final=True)

    def test_candidate_must_match_direct_references(self):
        rows = [json.loads(line) for line in CANDIDATE.read_text().splitlines()]
        self.assertEqual(set(alpha6_results(rows)), {"muse", "big", "video", "long"})
        for bad in (rows[:-1], rows[::-1]):
            with self.assertRaises(ValueError):
                alpha6_results(bad)
        for row in rows:
            if row["workload"] == "long":
                # A consistent but unrelated answer in both modes is insufficient.
                row["answer_sha256"] = ["0"*64]*2
        with self.assertRaisesRegex(ValueError, "original outputs"):
            alpha6_results(rows)

    def test_no_dropped_runs_or_reordered_pairs(self):
        rows = read()
        with self.assertRaises(ValueError):
            replay(rows[:-1])
        rows[:2] = reversed(rows[:2])
        with self.assertRaises(ValueError):
            replay(rows)
