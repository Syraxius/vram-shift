"""Driver error paths and malformed supervisor replies, using a CPU-only CUDA stub."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from experiment.run import BUDGET, ROOT

TRANSCRIPT = [f"ready 65536 {BUDGET}", f"alloc 1 {BUDGET}",
              f"saved 1 65536 {BUDGET}", "free 2 0", "freed 2"]
REPLIES = ["go 1", "allocated 0 0", "go 2", f"released {BUDGET}"]


class NativeTests(unittest.TestCase):
    def test_compact_page_lifetimes(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("compact-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/compact_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    def test_transfer_tiles_and_preload_rollback(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("tile-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/tiles_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    def test_windows_remote_placement_and_allocation_rollback(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("remote-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/remote_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    def test_windows_cold_weight_lifetime(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("cold-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/cold_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    def test_windows_layer_restore(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("layer-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/layer_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    def test_windows_physical_device_restore(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("group-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/group_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    def test_windows_safe_point_races(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("safe-point-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/safe_point_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    def test_windows_client_vmm_lifetimes(self):
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        program = self.program.with_name("vmm-test")
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O2",
                                   "tests/vmm_stub.c", "-o", program], cwd=ROOT, timeout=90, check=True)
        subprocess.run([program], check=True, timeout=5)

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.program = Path(directory.name) / "slot-test"
        compiler = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        subprocess.run(compiler + ["-std=gnu11", "-Wall", "-Wextra", "-Werror", "-O1",
                                   "-Itests/cuda_stub", "tests/slot_stub.c", "-ldl",
                                   "-o", cls.program], cwd=ROOT, timeout=90, check=True)

    def check_worker(self, events, fault="none", replies=REPLIES, success=False):
        result = subprocess.run([self.program, fault], timeout=5, capture_output=True,
                                text=True, input="".join(s + "\n" for s in replies))
        self.assertEqual(result.returncode, 0 if success else 70, result.stderr)
        self.assertEqual(result.stdout.splitlines(), TRANSCRIPT[:events])
        if success:
            self.assertEqual(result.stderr, "")
        else:
            self.assertIn("slot failure", result.stderr)

    def test_save_restore_with_destroyed_backing(self):
        self.check_worker(5, success=True)

    def test_driver_failures_never_report_failed_operation_as_complete(self):
        for fault, events in [("create", 1), ("map", 1), ("access", 1),
                              ("sync", 2), ("save", 2), ("unmap", 2),
                              ("restore", 3), ("release_va", 4)]:
            with self.subTest(fault=fault):
                self.check_worker(events, fault=fault)

    def test_supervisor_eof_stops_worker_at_each_stage(self):
        for i in range(4):
            with self.subTest(stage=i):
                self.check_worker(i + 1, replies=REPLIES[:i])

    def test_corrupt_grants_offsets_and_charges(self):
        for i, bad in [(0, "go -1"), (0, f"go {2**64}"), (0, "go 0"),
                       (1, "allocated 1 0"), (1, "allocated 256 0"),
                       (1, "allocated 0 256"), (1, "allocated 0 0 extra"),
                       (2, "go 1"), (2, "go 2 trailing"), (3, "released 0"),
                       (3, f"released {BUDGET+256}"), (3, "released -1")]:
            with self.subTest(reply=bad):
                replies = REPLIES.copy()
                replies[i] = bad
                self.check_worker(i + 1, replies=replies)
