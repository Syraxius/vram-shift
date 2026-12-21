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
