"""Cross-check the public hardware record against the fixture and workflow."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "evidence/windows-host-extension.json").read_bytes())


class HostExtension(unittest.TestCase):
    def test_capacity_and_cold_turns(self):
        small, large = DATA["allocations"]
        self.assertEqual(small["prefix_mib"], 224)
        self.assertEqual(large["checked_mib"], 25 * 1024)
        self.assertGreater(large["checked_mib"], DATA["total_mib"])
        for row in (small, large):
            self.assertLessEqual(row["prefix_mib"], row["device_mib"])
            self.assertLessEqual(row["ram_mib"], row["host_limit_mib"])
            self.assertEqual(row["prefix_mib"] + row["ram_mib"], row["checked_mib"])
        turns = DATA["adaptive"]
        self.assertEqual(len(turns["modes"]), 14)
        self.assertEqual(turns["remote_mib"], [0, 0, 64, 0, 0, 0, 64, 0, 0, 64, 64, 64, 0, 64])

    def test_model_over_configured_budget(self):
        control = DATA["app_runs"]["sequential"]
        live = DATA["app_runs"]["extended"]
        graph = hashlib.sha256((ROOT / "workflows/qwen.json").read_bytes()).hexdigest()
        for row in (control, live):
            self.assertTrue(row["passed"] and row["cleanup_complete"] and row["same_instances"])
            self.assertEqual(row["graph_sha256"], graph)
            self.assertEqual(row["steps"], [2, 4, 6])
        self.assertTrue(live["matches_control"])
        self.assertEqual(live["round_trips"], 3)
        self.assertEqual(len(live["requests"]), 3)
        self.assertTrue(all(r["before_finish"] for r in live["requests"]))
        for key in ("frame_sha256", "reply_sha256"):
            self.assertEqual(live[key], control[key])
        self.assertEqual(len(live["frame_sha256"]), 1)
        self.assertEqual(len(live["reply_sha256"]), 3)
        host = live["llm_host_observed_bytes"]
        self.assertGreater(host, 0)
        self.assertLessEqual(host, live["llm_host_budget_mib"] << 20)
        self.assertGreater(min(live["llm_saved_bytes"]) + host, live["llm_device_budget_mib"] << 20)
