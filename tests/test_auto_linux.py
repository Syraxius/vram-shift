"""Exercise the packaged forwarding ABI and a hostile checkpoint driver offline."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


def client(case):
    import ctypes as c
    import fcntl
    import threading

    def until(predicate):
        end = time.monotonic() + 6
        while not predicate():
            if time.monotonic() > end:
                raise AssertionError("Linux gate timeout " + status())
            time.sleep(.01)

    def status():
        return (folder / f"app-{os.getpid()}").read_text().split("\t")[0]

    folder = Path(os.environ["XDG_CONFIG_HOME"]) / "vramshift-auto"
    d = c.CDLL("libcuda.so.1")
    if case.startswith("JOIN"):
        # Model a second server that cannot enter until the first one
        # has parked. Wait for actual demand, never a guessed delay.
        with (folder/"lease").open("a+b") as writer, (folder/"waiters").open("a+b") as signal:
            fcntl.flock(writer, fcntl.LOCK_EX)
            result = []
            thread = threading.Thread(target=lambda: result.append(d.cuInit(0)))
            thread.start()

            def queued():
                try:
                    fcntl.flock(signal, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                fcntl.flock(signal, fcntl.LOCK_UN)
                return False

            until(queued)
            fcntl.flock(writer, fcntl.LOCK_UN)
            thread.join(2)
            assert result == [0]
    else:
        assert d.cuInit(0) == 0
    assert status() == "active"
    ptr, query = c.c_void_p(), c.c_int(-1)
    assert d.cuGetProcAddress_v2(b"cuStreamSynchronize", c.byref(ptr), 12080,
                                 c.c_uint64(2), c.byref(query)) == 0
    assert query.value == 0 and ptr.value == c.cast(d.cuStreamSynchronize_ptsz, c.c_void_p).value
    sync = c.CFUNCTYPE(c.c_int, c.c_void_p)(ptr.value)
    assert sync(17) == 17
    if case.startswith("JOIN"):
        with (folder/"joining").open("r+b") as ask, (folder/"resident-b").open("rb") as second:
            fcntl.flock(ask, fcntl.LOCK_EX)
            time.sleep(.35)
            assert d.test_readings() == 0  # Context only, before the first allocation.
            slot = c.c_uint64()
            assert d.cuMemAlloc_v2(c.byref(slot), c.c_size_t(1 << 27)) == 0
            if case.startswith("JOIN_ACTIVE") or case == "JOIN_LOCK_BUSY":
                # Keep submitting faster than the idle interval. A parked
                # signaller alone cannot take a sample here.
                for _ in range(40):
                    assert sync(19) == 19
                    time.sleep(.006)
                assert d.test_readings() == 0
                with (folder/"pair-request").open("rb") as actual, (folder/"waiters").open("rb") as queued:
                    fcntl.flock(actual, fcntl.LOCK_EX)
                    if case in ("JOIN_ACTIVE_CANCEL", "JOIN_ACTIVE_PRESSURE"):
                        # The second measurement succeeded. Withdraw the
                        # request or start a real queue during driver drain.
                        until(d.test_at_lock)
                        assert d.test_readings() == 2
                        if case == "JOIN_ACTIVE_CANCEL":
                            fcntl.flock(actual, fcntl.LOCK_UN)
                        else:
                            fcntl.flock(queued, fcntl.LOCK_SH)
                        d.test_resume_lock()
                    else:
                        def progress():
                            assert sync(24) == 24
                            return d.test_readings() >= (3 if case in ("JOIN_ACTIVE", "JOIN_ACTIVE_LATE") else 2)

                        until(progress)
                    with (folder/"pair-offer").open("rb") as offer:
                        fcntl.flock(offer, fcntl.LOCK_SH)
                        if case == "JOIN_ACTIVE":
                            fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        else:
                            try:
                                fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            except BlockingIOError:
                                pass
                            else:
                                raise AssertionError("Unverified client admitted after refusal")
                        assert sync(22) == 22 and d.test_saves() == 0
                    if case == "JOIN_ACTIVE_PRESSURE":
                        until(lambda: status() == "parked")
                        assert d.test_saves() == 1
                return
            if case == "JOIN":
                until(lambda: d.test_readings() >= 3)
                until(lambda: status() == "active")
                assert sync(21) == 21
                fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
                # Hold the other slot while spending the reservation via
                # both public driver entry points. Check exact ABI forwarding.
                assert d.cuMemAlloc_v2(c.byref(slot), c.c_size_t(100)) == 0 and slot.value == 100
                assert d.cuMemCreate(c.byref(slot), c.c_size_t(62 << 20),
                                     c.byref(query), c.c_uint64(0)) == 0
                assert slot.value == 62 << 20
                assert d.test_saves() == d.test_attempts() == 0
            else:
                until(lambda: d.test_readings() >= 2)
                with (folder/"pair-offer").open("rb") as offer:
                    # Wait for refusal, then confirm that an idle peer
                    # alone never sends the owner through checkpoint.
                    fcntl.flock(offer, fcntl.LOCK_SH)
                    assert sync(27) == 27
                    assert status() == "active" and d.test_saves() == 0
                with (folder/"waiters").open("rb") as queued:
                    fcntl.flock(queued, fcntl.LOCK_SH)
                    until(lambda: status() == "parked")
                    assert d.test_saves() == 1
            fcntl.flock(ask, fcntl.LOCK_UN)
            return
    if case.startswith("IDLE"):
        with (folder/"waiters").open("rb") as waiter, (folder/"lease").open("rb") as lease:
            fcntl.flock(waiter, fcntl.LOCK_SH)
            until(lambda: status() == "parked")
            fcntl.flock(waiter, fcntl.LOCK_UN)
            assert sync(31) == 31
            until(lambda: status() == "active")
            assert d.test_attempts() == 1
            # First read, final read, then a restore recheck only for a
            # reader. A failed lock forces a fresh attempt without reuse.
            assert d.test_readings() == (2 if case == "IDLE_DRIFT" else 3)
            try:
                fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                assert case != "IDLE"
                return
            assert case == "IDLE"
            return
    if case == "FUTURE":
        assert d.cuGetProcAddress_v2(b"cuFutureKernel", c.byref(ptr), 14000,
                                     c.c_uint64(0), c.byref(query)) == 0
        assert c.CFUNCTYPE(c.c_int)(ptr.value)() == 123
        until(lambda: status() == "resident")
        return
    assert d.cuStreamBeginCapture_v2(None, 0) == 0
    with (folder/"waiters").open("rb") as waiter, (folder/"lease").open("rb") as lease:
        fcntl.flock(waiter, fcntl.LOCK_SH)
        time.sleep(.28)
        assert status() == "active"
        d.test_hold(1)
        thread = threading.Thread(target=sync, args=(0,))
        thread.start()
        until(d.test_syncing)
        assert d.cuStreamEndCapture(None, None) == 0
        time.sleep(.28)
        assert status() == "active"
        d.test_hold(0)
        thread.join(1)
        assert not thread.is_alive()
        if case in ("DENIED", "FALSE_SUCCESS"):
            until(lambda: status() == "resident")
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                assert sync(29) == 29
                return
            raise AssertionError("Lease released without a parked driver")
        until(lambda: status() == "parked")
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(waiter, fcntl.LOCK_UN)
        output = []
        calls = [threading.Thread(target=lambda: output.append(sync(31))) for _ in range(4)]
        for call in calls:
            call.start()
        until(lambda: status() == "waiting")
        assert not output
        fcntl.flock(lease, fcntl.LOCK_UN)
        if case != "ENDED":
            until(lambda: status() == "retrying")
            assert not output
        for call in calls:
            call.join(2)
        assert output == ([4] * 4 if case == "ENDED" else [31] * 4)
        if case != "ENDED":
            assert d.test_attempts() == 2
            until(lambda: status() == "active")
        if case == "BUSY":
            assert d.test_readings() == 2
            try:
                fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            raise AssertionError("A retry on one lease cannot establish two observations")
        if case in ("WARM", "NO_MONITOR"):
            fcntl.flock(waiter, fcntl.LOCK_SH)
            until(lambda: status() == "parked")
            fcntl.flock(waiter, fcntl.LOCK_UN)
            assert sync(11) == 11
            until(lambda: status() == "active")
            if case == "WARM":
                assert d.test_readings() == 3
                fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
                fcntl.flock(lease, fcntl.LOCK_UN)
            else:
                assert d.test_readings() == 2
                try:
                    fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    return
                raise AssertionError("Missing telemetry must retain the exclusive grant")


@unittest.skipUnless(sys.platform == "linux" and platform.machine() == "x86_64"
                     and os.getuid() != 0, "ordinary Linux x64 user required")
class AutomaticLinux(unittest.TestCase):
    def test_striped_readers(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp)/"readers"
            subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "tests/auto_readers_stub.c",
                            "-pthread", "-o", binary], cwd=ROOT, check=True)
            subprocess.run([binary], timeout=12, cwd=temp, check=True)
            subprocess.run(["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                            "experiment/auto_dispatch.c", "-ldl", "-pthread", "-o", Path(temp)/"dispatch"],
                           cwd=ROOT, check=True)

    def test_pair_reservations_and_growth(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp)/"pair"
            subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "tests/auto_pair_stub.c",
                            "-ldl", "-pthread", "-o", binary], cwd=ROOT, check=True)
            subprocess.run([binary], timeout=8, cwd=temp, check=True)

    def test_graph_pacing(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp)/"pacing"
            subprocess.run(["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                            "tests/auto_pacing_stub.c", "-ldl", "-pthread", "-o", binary],
                           cwd=ROOT, check=True)
            subprocess.run([binary], timeout=8, cwd=temp, check=True)

    def test_gate_with_fake_driver(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            driver, gate = base/"fake.so", base/"gate"
            subprocess.run(["cc", "-shared", "-fPIC", "-Wl,-Bsymbolic-functions",
                            "-Wall", "-Wextra", "-Werror", "tests/auto_driver.c", "-ldl",
                            "-o", driver], cwd=ROOT, check=True)
            subprocess.run(["bash", "packaging/linux-gate.sh", gate, driver], cwd=ROOT, check=True)
            (gate/"libnvidia-ml.so.1").symlink_to(driver)
            for case in ["RETRY", "BUSY", "DENIED", "FALSE_SUCCESS", "ENDED", "FUTURE",
                         "WARM", "NO_MONITOR", "IDLE", "IDLE_DRIFT", "IDLE_BUSY", "JOIN", "JOIN_DRIFT",
                         "JOIN_ACTIVE", "JOIN_ACTIVE_DRIFT", "JOIN_LOCK_BUSY", "JOIN_ACTIVE_LATE",
                         "JOIN_ACTIVE_CANCEL", "JOIN_ACTIVE_PRESSURE"]:
                with self.subTest(case=case):
                    config = base/case
                    settings = config/"vramshift-auto"
                    settings.mkdir(parents=True, mode=0o700)
                    lib = str(gate/"libcuda.so.1")
                    (settings/"enabled").write_text(lib)
                    (settings/"rules").write_text("")
                    env = dict(os.environ, XDG_CONFIG_HOME=str(config),
                               CUDA_INJECTION64_PATH=lib, LD_LIBRARY_PATH=str(gate))
                    env.pop("LD_PRELOAD", None)
                    env.pop("NVSB_ACTIVITY_FD", None)
                    env["TEST_"+case] = "1"
                    if case.startswith("IDLE"):
                        env["TEST_CLEAN_RESTORE"] = "1"
                    subprocess.run([sys.executable, "-B", __file__, case],
                                   timeout=14, env=env, check=True)


if __name__ == "__main__":
    client(sys.argv[1])
