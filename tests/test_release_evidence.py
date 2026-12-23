"""The README should reject mismatched outputs or incomplete paired samples."""
import json
from pathlib import Path
import unittest

from tools import replay_release as study
from tools.matrix_report import report


class AlphaFourTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(study.ARCHIVE.read_bytes())

    def test_release_and_control_counts(self):
        result = study.replay(self.data)
        win = result["windows"]
        self.assertEqual(win["images"]["trigger"]["concurrent"]["early"], 12)
        self.assertEqual(win["images"]["both"]["serial"]["cases"], 8)
        for mode in ("shared", "standalone"):
            self.assertEqual(win["headroom"][mode]["cases"], 16)
        self.assertEqual(win["headroom"]["shared"]["min_free_mib"], min(
            win["images"][key]["concurrent"]["min_free_mib"] for key in ("both", "shared2")))
        self.assertEqual(win["allocation"]["checked_mib"], 25 * 1024)
        self.assertEqual(win["basalt"]["large_changes"]["full4_vs_full7"],
                         ["p2048", "p1536", "p3072"])
        self.assertNotIn("full7", win["basalt"])
        linux = result["linux"]
        self.assertEqual(linux["servers"]["gpu"]["approved"], 0)
        self.assertEqual(linux["servers"]["spread"]["pairs"], 12)
        self.assertEqual(linux["wan"]["adaptive"]["first_ms"], 39)

    def test_fresh_windows_profiles(self):
        rows = json.loads(study.FIRST_RUN.read_bytes())
        self.assertEqual(study.first_run(rows), dict(profiles=3, median_ms=6867, verified_mib=72,
                                                     switches=11, resident=3, host=37))
        for field, key, value in [
            (rows[0], "catalog_changed", True), (rows[1], "apps_after", 1),
            (rows[1]["gpu"], "checked_at", rows[0]["gpu"]["checked_at"]),
            (rows[2]["gpu"], "bytes", 0), (rows[0]["plan"], "resident", 4),
            (rows[2]["inspect"]["uniform_experts"], "layers", 39),
        ]:
            with self.subTest(key=key):
                old, field[key] = field[key], value
                with self.assertRaises(ValueError):
                    study.first_run(rows)
                field[key] = old

    def test_windows_laptop_controls_and_live_ownership(self):
        doc = json.loads(study.LAPTOP.read_bytes())
        result = study.laptop_video(doc)
        self.assertEqual({k: v["early"] for k, v in result["reserve_256_mib"].items()},
                         dict(concurrent=6, adaptive=6))
        self.assertEqual({k: v["early"] for k, v in result["reserve_2048_mib"].items()},
                         dict(sequential=0, interrupt=6, native=0, concurrent=6, adaptive=6))
        runs = doc["rounds"][1]
        for field, key, value in [
            (doc["initial"]["standard"], "passed", True),
            (doc, "rounds", doc["rounds"][:1]),
            (doc["reserve_study"], "reserve_mib", 2048),
            (doc["reserve_study"]["rounds"][0]["adaptive"]["frame_sha256"], 5, "0"*64),
            (runs["adaptive"], "joint_owner_step", 0),
            (runs["adaptive"]["adaptive"], "mode", "exclusive"),
            (runs["interrupt"]["transfer_bytes"][1], "role", "llm"),
            (runs["interrupt"]["frame_sha256"], 0, "0"*64),
            (runs["concurrent"]["reply_sha256"], 1, "0"*64),
            (runs["native"]["requests"][0], "before_finish", True),
            (runs["sequential"], "total_ms", 0),
            (runs["concurrent"]["sampled_min_mib"], "free_vram", 99999),
        ]:
            with self.subTest(key=key):
                old, field[key] = field[key], value
                with self.assertRaises(ValueError):
                    study.laptop_video(doc)
                field[key] = old

    def test_release_rejects_mismatches(self):
        for field, key, value in [
            (self.data["images"]["trigger"]["rounds"][-1], "pixels", "0"*64),
            (self.data["images"]["both"]["rounds"][0], "tokens", 63),
            (self.data["images"]["direct"]["rounds"][2], "owners", 2),
            (self.data["images"]["direct2"], "standalone", False),
            (self.data["images"]["shared2"]["warm"], "pixels", "0"*64),
            (self.data["images"]["more"]["screen"]["rounds"][0], "serial_us", 0),
            (self.data["videos"]["m1"]["checkpoints"][1], "managed_memory", False),
            (self.data["videos"]["a2"], "total_ms", 1),
            (self.data["videos"]["d1"], "frame_sha256", []),
            (self.data["servers"]["spread"]["rounds"][0][0]["serial"], "outputs", ["1"*64]*2),
            (self.data["basalt"]["split7"]["rows"][1], "sha256", "0"*64),
            (self.data["basalt"]["native4"], "workers", 6),
            (self.data["allocation"], "prefix_mib", 0),
            (self.data["three"], "same_instances", False),
            (self.data["basalt_linux"], "second", "0"*64),
            (self.data, "revision", "0"*40),
        ]:
            with self.subTest(key=key):
                original, field[key] = field[key], value
                with self.assertRaises(ValueError):
                    study.replay(self.data)
                field[key] = original

    def test_native_control_cannot_just_match_itself(self):
        for row in self.data["images"]["direct"]["rounds"]:
            if row["seed"] == 710:
                row["text"] = "a"*64
        with self.assertRaisesRegex(ValueError, "direct vs shared"):
            study.replay(self.data)

    def test_timing_is_separate_from_correctness(self):
        matrix = report(Path(__file__).resolve().parents[1] / "evidence/matrix-d433ab5")
        self.assertTrue(matrix["complete"])
        self.assertEqual(matrix["observed"], 320)
        self.assertFalse(matrix["timing_pass"])
        self.assertEqual([g["group"][1] for g in matrix["groups"] if not g["timing_pass"]], ["wan"]*4)
