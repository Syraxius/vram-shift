"""Cross-check archived timings, outputs and actual admission decisions."""
import json
import unittest

from tools import replay_lanes as lanes


class LaneExperiments(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(lanes.ARCHIVE.read_bytes())

    def test_direct_controls_and_verified_projections(self):
        scores = lanes.replay(self.data)
        self.assertEqual(scores["studies"]["windows-trio"]["selected"], ["host-kv", "gpu", "gpu"])
        self.assertEqual(scores["studies"]["linux-pair"]["different_outputs"], 5)
        self.assertEqual(scores["studies"]["windows-threads"]["selected"], ["threads-8"])
        for os_name in ("linux", "windows"):
            self.assertEqual(scores[os_name]["lanes"]["events"], 12)
            self.assertGreater(scores[os_name]["release"]["events"], scores[os_name]["lanes"]["events"])
            self.assertEqual(scores[os_name]["balanced"]["events"], 0)
            self.assertLess(scores[os_name]["lanes"]["together_us"], scores[os_name]["release"]["together_us"])

    def test_digest_veto_and_unmatched_control(self):
        self.data["windows"]["cpu2"]["trials"][0]["digests"][0] = "1"*64
        request = lanes.study(self.data, "windows", 3)
        chosen = lanes.screen(request)
        self.assertEqual(chosen["different_outputs"], 4)
        self.assertEqual(chosen["selected"][0], "gpu")
        with self.assertRaisesRegex(ValueError, "different output"):
            lanes.replay(self.data)

    def test_unconfirmed_ownership_and_undercharging(self):
        run = self.data["linux"]["lanes"]
        run["trials"][0]["owners"] = [1, 2]
        with self.assertRaisesRegex(ValueError, "owner"):
            lanes.measure("linux", run)
        run["launch"]["adaptive"]["reserved_mib"] -= 1
        with self.assertRaisesRegex(ValueError, "reserve"):
            lanes.measure("linux", run)

    def test_incomplete_and_mislabelled_runs(self):
        run = self.data["windows"]["lanes"]
        for field, value in (("passed", False), ("stopped", False), ("tokens", 16),
                             ("trials", run["trials"][1:]), ("event_count", 0)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                lanes.measure("windows", dict(run, **{field:value}))
        self.data["linux"]["timeout"]["passed"] = True
        with self.assertRaisesRegex(ValueError, "timeout"):
            lanes.replay(self.data)

    def test_lost_checkpoint_and_different_pixels(self):
        self.data["restore"].pop()
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            lanes.memory(self.data)
        self.data["images"]["fast"]["rounds"][0]["pixels"] = "a"*64
        with self.assertRaisesRegex(ValueError, "changed"):
            lanes.images(self.data)
