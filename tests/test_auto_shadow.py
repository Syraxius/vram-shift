from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class AutomaticSnapshots(unittest.TestCase):
    def test_every_cache_and_oom_position(self):
        with tempfile.TemporaryDirectory() as folder:
            cc = ["cc"] if shutil.which("cc") else ["zig", "cc"]
            source = Path(__file__).with_name("auto_shadow_stub.c")
            binary = Path(folder) / "shadows"
            subprocess.run(cc + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                                 str(source), "-o", str(binary)], timeout=90, check=True)
            subprocess.run([binary], timeout=10, check=True)
