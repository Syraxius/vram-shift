"""Replay real paired clocks and reject unmatched concurrency evidence."""
import json
import unittest

from tools.replay_joint import ARCHIVE, finish, study, summary, validate, wait


class ConcurrentReplay(unittest.TestCase):
    def setUp(self):
        self.archive = json.loads(ARCHIVE.read_bytes())
        self.rows = validate(self.archive)

    def test_deadline_and_both_outputs(self):
        self.assertEqual(sum(len(rows) for rows in self.rows.values()), 84)
        self.assertEqual(sum(row["image_us"] > row["reply_us"] for row in self.rows["independent"]), 2)
        for name in ("independent", "trigger", "cache"):
            with self.subTest(profile=name):
                pairs = study(self.rows[name], "0" * 64)
                self.assertEqual([len(part) for part in pairs["rounds"]], [4, 4])
                for part in pairs["rounds"]:
                    for case in part:
                        a, b = case["serial"], case["concurrent"]
                        self.assertEqual(a["outputs"], b["outputs"])
                        self.assertLess(b["sent_us"], b["background_us"])
                        self.assertGreaterEqual(a["sent_us"], a["background_us"])
        data = summary(self.rows["trigger"])
        self.assertEqual(data["concurrent"]["early"], 12)
        self.assertEqual(data["concurrent"]["total_s"], 60.949)
        self.assertEqual(data["serial"]["total_s"], 83.049)
        self.assertEqual(summary(self.rows["independent"])["concurrent"]["total_s"], 34.061)
        self.assertEqual(summary(self.rows["priority"])["exclusive"]["total_s"], 57.867)
        self.assertGreater(summary(self.rows["cache"])["concurrent"]["total_s"],
                           summary(self.rows["cache"])["serial"]["total_s"])

    def test_measure_trigger_time_separately(self):
        row = self.rows["trigger"][0]
        self.assertEqual(wait(row), row["first_us"] - row["steps_us"][1])
        self.assertGreater(wait(row), row["first_us"] - row["sent_us"])
        longer = dict(row, image_us=row["reply_us"] + 1)
        self.assertEqual(finish(longer), longer["image_us"])

    def test_reject_reordered_missing_or_duplicated_runs(self):
        part = self.rows["trigger"]
        part[1], part[2] = part[2], part[1]
        with self.assertRaises(ValueError):
            validate(self.archive)
        for records in (part[1:], part + part[:1]):
            with self.assertRaises(ValueError):
                study(records, "0" * 64)

    def test_reject_bad_clock_or_result(self):
        row = self.rows["trigger"][4]
        for key, value in (("sent_us", row["image_us"]), ("ready_us", 1), ("transfers", ["copied"]),
                           ("owners", 1), ("steps_us", row["steps_us"][:-1]), ("free_mib", 0),
                           ("text", "f" * 64), ("pixels", "f" * 64), ("prompt_tokens", 3)):
            with self.subTest(key=key):
                original, row[key] = row[key], value
                with self.assertRaises(ValueError):
                    validate(self.archive)
                row[key] = original

    def test_reject_changed_control_and_false_live_vote(self):
        row = self.rows["priority"][0]
        row["text"] = "0" * 64
        with self.assertRaises(ValueError):
            validate(self.archive)
        self.archive = json.loads(ARCHIVE.read_bytes())
        self.archive["runs"]["trigger"]["screen"]["rounds"][0]["concurrent_us"] = 1
        with self.assertRaises(ValueError):
            validate(self.archive)
