"""Run the dynamic runtime interposer against a tiny ABI stub."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


STUB = r"""
#include <stdlib.h>
#include <assert.h>
#include <stdint.h>
int cudaGetDeviceCount(int *n) { *n = getenv("MANY") ? 2 : 1; return 0; }
int cudaDeviceGetAttribute(int *out, int attr, int d) {
    assert(attr == 89 && d == 0);
    *out = !getenv("LIMITED");
    return !!getenv("ERROR");
}
int cudaMalloc(void **p, size_t n) { *p = (void *)(uintptr_t)2; return 0; }
int cudaMallocManaged(void **p, size_t n, unsigned flags) {
    assert(flags == 1 && n >= (1 << 20));
    if (getenv("OOM")) return 2;
    *p = (void *)(uintptr_t)3;
    return 0;
}
"""
CLIENT = r"""
#include <stdio.h>
#include <stdint.h>
int cudaMalloc(void **, size_t);
int main(void) {
    for (size_t n = (1u<<20)-1; n <= (1u<<20); ++n) {
        void *p = NULL;
        int rc = cudaMalloc(&p, n);
        printf("%d/%zu ", rc, (size_t)(uintptr_t)p);
    }
}
"""


@unittest.skipUnless(sys.platform == "linux", "ELF preload")
class AllocationTests(unittest.TestCase):
    def test_capability_and_runtime_boundaries(self):
        root = Path(__file__).resolve().parents[1]
        cc = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        with tempfile.TemporaryDirectory() as directory:
            lib = Path(directory) / "allocator.so"
            subprocess.run(cc + ["-Wall", "-Werror", "-fPIC", "-shared", "experiment/linux_allocator.c",
                                "-ldl", "-pthread", "-o", lib], cwd=root, check=True, timeout=60)
            subprocess.run(cc + ["-fPIC", "-shared", "-x", "c", "-", "-o", "libstub.so"],
                           input=STUB, text=True, cwd=directory, check=True, timeout=60)
            subprocess.run(cc + ["-x", "c", "-", "-L.", "-lstub", "-o", "probe"],
                           input=CLIENT, text=True, cwd=directory, check=True, timeout=60)
            for mode, expected in (("OFF", "0/2"), ("ON", "0/3"), ("MANY", "0/2"),
                                   ("LIMITED", "0/2"), ("ERROR", "0/2"), ("OOM", "2/0")):
                with self.subTest(mode=mode):
                    env = dict(os.environ, LD_PRELOAD=str(lib), LD_LIBRARY_PATH=directory,
                               VRAMSHIFT_ALLOCATOR="" if mode == "OFF" else "managed")
                    env[mode] = "1"
                    result = subprocess.check_output(["./probe"], env=env, cwd=directory,
                                                     text=True, timeout=5)
                    self.assertEqual(result.split(), ["0/2", expected])
