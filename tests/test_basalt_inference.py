"""Offline checks for the Windows Basalt benchmark."""
import json
from pathlib import Path
import tempfile
import unittest

from experiment.basalt_inference import costs, fixtures
from tools.replay_inference import ARCHIVE, cases, compare, metrics, profile_ms, tuning, validate


class BasaltInferenceTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(ARCHIVE.read_bytes())

    def test_paired_memory_and_timing(self):
        rows = validate(self.data)
        self.assertEqual(sum(map(len, rows.values())), 288)
        for suffix, wins in (("a", 4), ("b", 6)):
            original, compact = "original-" + suffix, "compact-" + suffix
            self.assertEqual(compare(rows, original, compact), [])
            paired = list(zip(rows[original], rows[compact]))
            self.assertEqual({(a["mappings"], b["mappings"]) for a, b in paired}, {(143, 39)})
            self.assertEqual({a["tracked"] - b["tracked"] for a, b in paired}, {208 << 20})
            self.assertEqual(sum(b["total_ms"] < a["total_ms"] for a, b in paired), wins)
            self.assertFalse(any(k.startswith("d") for k in compare(rows, "native-" + suffix, compact)))
        self.assertAlmostEqual(metrics(rows["compact-a"] + rows["compact-b"])["decode_tps"], 325.87, 2)
        self.assertIsNone(metrics(rows["fresh"])["decode_tps"])

    def test_tuner_preserves_mismatches(self):
        rows = validate(self.data)
        a, b = [tuning(rows, k) for k in ("a", "b")]
        self.assertTrue({t["case"] for t in a["baseline"]["trials"]}.isdisjoint(
            t["case"] for t in b["baseline"]["trials"]))
        self.assertEqual(sum(t["elapsed_us"] for t in a["baseline"]["trials"]), 6202595)
        self.assertEqual(sum(t["first_token_us"] for t in a["baseline"]["trials"]), 1569692)
        screen = tuning(rows, "settings")
        fast = next(p for p in screen["candidates"] if p["name"] == "short0")
        self.assertEqual(len(fast["trials"]), 12)
        self.assertEqual(sum(x["output_sha256"] != y["output_sha256"]
                             for x, y in zip(screen["baseline"]["trials"], fast["trials"])), 4)
        self.assertEqual(compare(rows, "compact-a", "short0"), ["d0", "d2", "d3", "d5"])
        self.assertEqual(compare(rows, "fresh", "fresh64"), [])
        with self.assertRaises(ValueError):
            compare(rows, "fresh", "compact-a")

    def test_malformed_runs(self):
        run = self.data["runs"]["compact-a"]
        for record, field, value in [(run, "rows", run["rows"][:-1]),
                                     (run["config"], "expert_slots", "9100"),
                                     (run["rows"][1], "first_ms", float("nan")),
                                     (run["rows"][1], "total_ms", 0.1),
                                     (run["rows"][1], "sha256", "abc"),
                                     (run["rows"][2], "generated", 191),
                                     (run["rows"][2], "prompt", 37)]:
            with self.subTest(field=field):
                old, record[field] = record[field], value
                with self.assertRaises(ValueError):
                    validate(self.data)
                record[field] = old

    def test_profile_excludes_warmup_and_log_text(self):
        run = self.data["runs"]["profile"]
        counters = run["profile_counters"]
        lines = ["private log line"] + [
            "VRAMSHIFT_COSTS " + " ".join(map(str, counters[key])) for key in ("warm", "final")]
        self.assertEqual(costs(lines, 2), counters)
        self.assertIsNone(costs(lines[:1], 1))
        with self.assertRaises(RuntimeError):
            costs(lines, 3)
        self.assertAlmostEqual(sum(profile_ms(run).values()), 25.34, 2)
        counters["final"][0] = 0
        with self.assertRaises(ValueError):
            validate(self.data)

    def test_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            bench = Path(tmp) / "data/bench"
            bench.mkdir(parents=True)
            for name, length in (("conv", 38), ("struct", 98), ("prose", 19)):
                (bench / (name + ".ids")).write_text(",".join(["1"] * length))
            (bench / "prefill.ids").write_text("7,\n" + ",".join(map(str, range(14000))) + "\n,8")
            for fresh in (False, True):
                actual = list(fixtures(Path(tmp), fresh))
                self.assertEqual([(name, len(ids.split(",")), cap) for name, cap, ids in actual],
                                 list(cases(fresh)))
                self.assertEqual(actual[1][2].split(",")[1], "8250" if fresh else "0")
            (bench / "conv.ids").write_text("1,2\nGEN 3")
            with self.assertRaises(RuntimeError):
                list(fixtures(Path(tmp)))
