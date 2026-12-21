import platform
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from experiment.restore_metrics import summarize


class TransferTests(unittest.TestCase):
    def test_reporting_uses_paired_samples_and_excludes_untimed_wakes(self):
        def trial(park, restore, upload, pinned=0):
            return dict(mib=16, blocks=4, mode="parallel", chunk_kib=4096, bytes=16777216,
                        pinned_bytes=pinned, pool_bytes=33554432, fallback=0, save_ms=park - 1,
                        unmap_ms=1, restore_ms=restore, mapping_ms=int(upload > 0), upload_ms=upload)

        samples = [trial(10, 10, 8), trial(20, 40, 10), trial(30, 20, 0), trial(5, 5, 0, 16777216)]
        a, b = list(summarize(samples))
        self.assertEqual(a[1:], (3, 20, 20, 50, 2, 10))
        self.assertEqual(b[1:], (1, 5, 5, 10, 0, None))

    @unittest.skipUnless(platform.machine().lower() in ("x86_64", "amd64"), "Windows x64 transfer code")
    def test_native_pipeline_delayed_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "transfer"
            cc = ["cc"] if shutil.which("cc") else ["zig", "cc"]
            source = Path(__file__).with_name("transfer_stub.c")
            subprocess.run(cc + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                                 str(source), "-o", str(binary)], timeout=90, check=True)
            result = subprocess.run([binary], timeout=10, check=True, capture_output=True, text=True)
            self.assertIn("PASS transfer ring", result.stdout)

    def test_snapshot_experiment_replays_complete_rounds(self):
        import json
        import math

        archive = Path(__file__).resolve().parents[1] / "evidence/windows-snapshot-4090.jsonl"
        rows = [json.loads(line) for line in archive.read_text().splitlines()]
        groups = [(model, "file") for model in ("glimmer", "qwen", "wan", "vae")]
        groups.extend([("glimmer", "mixed"), ("glimmer", "tail")])
        expected = []
        for sample, pattern in groups:
            modes = ["raw", "reuse", "zero", "file", "ans"]
            if pattern != "file":
                modes.remove("file")
            for r in range(8):
                for mode in (modes[::-1] if r % 2 else modes):
                    expected.append((sample, pattern, r, mode))
        self.assertEqual([(x["sample"], x["pattern"], x["round"], x["mode"]) for x in rows], expected)
        for row in rows:
            with self.subTest(sample=row["sample"], pattern=row["pattern"], mode=row["mode"], r=row["round"]):
                n = 512 << 20
                self.assertEqual(row["bytes"], n)
                self.assertEqual(row["verified"], n)
                for t in (row["park_ms"], row["restore_ms"]):
                    self.assertTrue(math.isfinite(t) and t > 0)
                mode = row["mode"]
                # A single nonzero final byte must prevent even one skipped tile.
                zeros = 64 if mode == "zero" and row["pattern"] == "mixed" else 0
                self.assertEqual(row["zero_tiles"], zeros)
                if mode == "ans":
                    self.assertGreater(row["codec_workspace"], 0)
                    self.assertTrue(0 < row["saved"] <= n)
                    self.assertEqual(row["saved"], row["uploaded"])
                else:
                    self.assertEqual(row["codec_workspace"], 0)
                    unchanged = row["pattern"] == "file" and mode in ("file", "reuse")
                    self.assertEqual(row["uploaded"], n - (zeros << 22))
                    self.assertEqual(row["saved"], 0 if unchanged else row["uploaded"])
