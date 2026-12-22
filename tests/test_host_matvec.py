"""Check the actual application runs separately from the PyTorch benchmark."""
import hashlib
import json
from pathlib import Path
from statistics import median
import unittest

from experiment.host_matvec import CASES, HALF, COLUMNS, schedule, summary

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "evidence/windows-host-matvec.json").read_bytes())


class HostMatvec(unittest.TestCase):
    def test_balanced_pairs(self):
        order = list(schedule(16))
        self.assertEqual(len(order), 2 * len(CASES) * 16)
        for case in range(len(CASES)):
            seq = [(pair, mixed) for pair, i, mixed in order if case == i]
            self.assertEqual(sum(mixed for _, mixed in seq[::2]), 8)
            for pair in range(16):
                self.assertCountEqual(seq[2*pair:2*pair+2], [(pair, False), (pair, True)])

    def test_samples(self):
        runs = DATA["matvec_runs"]
        self.assertEqual(len(runs), 2)
        for run in runs:
            self.assertEqual((run["half_bytes"], run["columns"]), (HALF, COLUMNS))
            self.assertEqual(len(run["cases"]), len(CASES))
            for row in run["cases"]:
                self.assertEqual(len(bytes.fromhex(row["sha256"])), 32)
                for key in ("full_us", "mixed_us"):
                    self.assertEqual(len(row[key]), run["pairs"])
                    for restore, total in row[key]:
                        self.assertTrue(0 < restore < total)
        rows = list(summary(runs))
        self.assertEqual([r[4] for r in rows], [32, 32, 23, 0, 21, 0])
        self.assertTrue(all(r[5] == 32 for r in rows))
        self.assertEqual(rows[0][2:4], (16729.5, 9591))
        self.assertEqual(rows[-1][2:4], (17718.5, 66081.5))

    def test_mismatched_results_rejected(self):
        runs = json.loads(json.dumps(DATA["matvec_runs"]))
        runs[1]["cases"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            list(summary(runs))

    def test_interrupted_images_and_replies(self):
        apps = DATA["app_runs"]
        reference = apps["reference"]
        graph = hashlib.sha256((ROOT / "workflows/qwen.json").read_bytes()).hexdigest()
        self.assertEqual(len(reference["frame_sha256"]), 1)
        self.assertEqual(len(reference["reply_sha256"]), 3)
        for name, row in apps.items():
            interrupted = name != "reference"
            self.assertTrue(row["passed"] and row["cleanup_complete"] and row["same_instances"])
            self.assertEqual(row["round_trips"], 3 if interrupted else 0)
            self.assertEqual(row["graph_sha256"], graph)
            for key in ("frame_sha256", "reply_sha256"):
                self.assertEqual(row[key], reference[key])
            self.assertEqual([q["step"] for q in row["requests"]], [2, 4, 6])
            for q in row["requests"]:
                self.assertEqual(q["before_finish"], interrupted)
                self.assertEqual(q["sent_ms"] + q["completion_ms"] < row["render_ms"], interrupted)
            if interrupted:
                self.assertTrue(row["matches_control"])
                self.assertEqual(median(q["first_token_ms"] for q in row["requests"]),
                                 {"conservative": 3781, "performance": 1687}[name])
