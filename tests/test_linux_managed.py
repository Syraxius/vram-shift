"""Test the real Linux activity library against a tiny CUDA ABI fixture."""
import mmap
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == "linux" and platform.machine() == "x86_64",
                     "Linux x86-64 only")
class ManagedTests(unittest.TestCase):
    def test_managed_allocation_required_and_drain_is_authenticated(self):
        cc = ["cc"] if shutil.which("cc") else ["zig", "cc"]
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            for source, name in (("experiment/linux_managed.c", "managed.so"),
                                 ("tests/managed_stub.c", "libcuda.so.1")):
                subprocess.run(cc + ["-std=gnu11", "-fPIC", "-shared", "-O2", "-Wall", "-Werror",
                                     source, "-ldl", "-pthread", "-o", Path(tmp)/name],
                               cwd=root, check=True, timeout=90)
            for case in ("OK", "LIMITED", "MANY", "FAIL_SYNC", "OPEN"):
                with self.subTest(case=case), tempfile.TemporaryFile() as f:
                    f.truncate(16)
                    with mmap.mmap(f.fileno(), 16) as mem:
                        env = dict(os.environ, NVSB_ACTIVITY_PORT="30002", NVSB_ACTIVITY_FD=str(f.fileno()),
                                   LD_PRELOAD=str(Path(tmp)/"managed.so"), LD_LIBRARY_PATH=tmp)
                        env[case] = "1"
                        # Duplicate the descriptor for observations in the test process.
                        fd = os.dup(f.fileno())
                        try:
                            subprocess.run([sys.executable, "-B", "-c", WORKER, str(fd), case],
                                           pass_fds=(f.fileno(), fd), env=env, check=True, timeout=8)
                        finally:
                            os.close(fd)
                        self.assertEqual(mem[12], 1 if case == "OK" else 3)


WORKER = """
import ctypes as c, mmap, sys, time
m=mmap.mmap(int(sys.argv[1]),16)
case=sys.argv[2]
driver=c.CDLL("libcuda.so.1", mode=c.RTLD_GLOBAL)
lib=c.CDLL(None)
p=c.c_void_p()
assert m[8]==1 and m[12]==0
assert lib.cudaMallocManaged(c.byref(p),c.c_size_t(2**20),0)==1
assert not lib.cudaMallocManaged(c.byref(p),c.c_size_t(256),1)
assert p.value==256 and m[12]==0
assert not lib.cudaMallocManaged(c.byref(p),c.c_size_t(2**20),1)
assert p.value==2**20
def wait(state):
    until=time.monotonic()+2
    while m[12]!=state:
        assert time.monotonic()<until, (case,m[12])
        time.sleep(0.001)
if case in ('MANY','LIMITED'):
    wait(3)
else:
    wait(1)
    m[0]=int(case!='OPEN')
    for _ in range(10 if case=='OK' else 1):
        m[12]=2
        lib.syscall(202,c.byref(c.c_uint32.from_buffer(m,12)),1,1)
        wait(1 if case=='OK' else 3)
"""
