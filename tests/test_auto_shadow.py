from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class AutomaticSnapshots(unittest.TestCase):
    def test_conflicts_acknowledgement_and_timeout(self):
        self.exercise("auto_credit_stub.c")

    def test_retained_blocks_and_host_slice_ownership(self):
        self.exercise("auto_retention_stub.c")

    def test_return_window_limits_rounding_and_startup(self):
        self.exercise("auto_window_stub.c")

    def test_fixed_input_rejects_partial_view_or_partial_budget(self):
        self.exercise("auto_fixed_input_stub.c")

    def test_fills_require_every_fenced_vote_for_every_run(self):
        self.exercise("auto_fill_stub.c")

    def test_sparse_layout_tail_replacement_and_fallback(self):
        self.exercise("auto_sparse_stub.c")

    def test_every_cache_and_oom_position(self):
        self.exercise("auto_shadow_stub.c")

    def exercise(self, filename):
        with tempfile.TemporaryDirectory() as folder:
            cc = ["cc"] if shutil.which("cc") else ["zig", "cc"]
            source = Path(__file__).with_name(filename)
            binary = Path(folder) / "shadows"
            subprocess.run(cc + ["-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                                 str(source), "-o", str(binary)], timeout=90, check=True)
            subprocess.run([binary], timeout=10, check=True)
