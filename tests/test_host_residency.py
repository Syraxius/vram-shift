"""Replay Experiment 21 without CUDA, including failed and partial transfers."""
from contextlib import ExitStack
import json
from pathlib import Path
import unittest

from experiment.host_residency import Block, DEVICE, HOST_NUMA, SIZE, compare

ROOT = Path(__file__).resolve().parents[1]


class Driver:
    def __init__(self):
        self.mappings = {}
        self.handles = {}
        self.fail = set()
        self.busy = False
        self.launches = []

    def drain(self):
        if "drain" in self.fail:
            raise RuntimeError("drain")
        self.busy = False

    def create(self, tier):
        if "allocate" in self.fail:
            raise MemoryError("allocate")
        handle = object()
        self.handles[handle] = [tier, b""]
        return handle

    def release(self, handle):
        assert handle not in self.mappings.values()
        del self.handles[handle]

    def map(self, i, handle, tier):
        assert not self.busy and i not in self.mappings
        assert self.handles[handle][0] == tier
        if (i, tier) in self.fail:
            raise RuntimeError(f"map {i} {tier}")
        self.mappings[i] = handle
        if i != 2 and tier == HOST_NUMA and "remap" in self.fail:
            self.handles[handle][1] = b"corrupt"

    def unmap(self, i):
        assert not self.busy
        del self.mappings[i]

    def read(self, i):
        return self.handles[self.mappings[i]][1]

    def write(self, i, value):
        self.handles[self.mappings[i]][1] = value

    def upload(self, data):
        self.write(0, data[:SIZE])
        self.write(1, data[SIZE:])

    def copy(self, dst, src):
        assert not self.busy
        self.write(dst, b"corrupt" if "copy" in self.fail else self.read(src))

    def invert(self, length):
        assert set(self.mappings) == {0, 1}
        self.launches.append(tuple(self.handles[self.mappings[i]][0] for i in range(2)))
        for i in range(length // SIZE):
            self.write(i, bytes(v ^ 255 for v in self.read(i)))


class HostResidency(unittest.TestCase):
    def test_hardware_replay(self):
        api = Driver()
        result = compare(api)
        recorded = json.loads((ROOT / "evidence/windows-host-residency.json").read_bytes())
        self.assertEqual(result, recorded["result"])
        self.assertEqual(api.launches, [(DEVICE, DEVICE)] * 3 + [(DEVICE, HOST_NUMA)] * 3)
        self.assertFalse(api.mappings or api.handles)
        full, mixed = result["full_restore"], result["mixed"]
        self.assertEqual(full["pre_launch_restore_bytes"], 6 * SIZE)
        self.assertEqual(mixed["pre_launch_restore_bytes"], 3 * SIZE)
        self.assertEqual(mixed["final_promotion_bytes"], SIZE)
        self.assertEqual(mixed["remote_kernel_span_bytes"], SIZE)

    def test_stop_on_failure_and_preserve_original(self):
        for error in ("allocate", "drain", (2, HOST_NUMA), "copy", (0, HOST_NUMA), "remap"):
            with self.subTest(error=error), ExitStack() as stack:
                api = Driver()
                block = Block(api, stack, 0)
                original = block.handle
                api.write(0, b"original")
                api.fail.add(error)
                with self.assertRaises((MemoryError, RuntimeError)):
                    block.move(HOST_NUMA)
                self.assertEqual(api.mappings, {0: original})
                self.assertEqual(api.read(0), b"original")
                self.assertEqual(list(api.handles), [original])
                self.assertEqual(block.tier, DEVICE)
                self.assertFalse(api.launches)

    def test_failed_rollback_aborts_before_kernel(self):
        api = Driver()
        # Only fail when reinstalling the *original* device backing.
        with ExitStack() as stack:
            block = Block(api, stack, 0)
            api.fail.update({(0, HOST_NUMA), (0, DEVICE)})
            with self.assertRaisesRegex(RuntimeError, "map 0 1"):
                block.move(HOST_NUMA)
            self.assertFalse(block.mapped)
            with self.assertRaisesRegex(RuntimeError, "missing original"):
                block.move(DEVICE)
            self.assertFalse(api.launches)
        self.assertFalse(api.mappings or api.handles)

    def test_remote_write_survives_failed_promotion_and_retry(self):
        api = Driver()
        with ExitStack() as stack:
            block = Block(api, stack, 0)
            api.write(0, b"stale")
            block.move(HOST_NUMA)
            api.write(0, b"new")
            api.busy = True
            self.assertEqual(block.move(HOST_NUMA), 0)
            api.fail.add((0, DEVICE))
            with self.assertRaisesRegex(RuntimeError, "map 0 1"):
                block.move(DEVICE)
            self.assertEqual(api.read(0), b"new")
            api.fail.clear()
            self.assertEqual(block.move(DEVICE), SIZE)
            self.assertEqual(api.read(0), b"new")
            with self.assertRaises(ValueError):
                block.move(0)
        self.assertFalse(api.mappings or api.handles)
