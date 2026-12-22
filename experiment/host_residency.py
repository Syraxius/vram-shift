"""Isolated CUDA Driver API experiment. Never attaches to a running process."""
import argparse
from contextlib import ExitStack
import ctypes as c
import hashlib
import json
import os

if __package__:
    from .driver_client import PTX, check
else:
    from driver_client import PTX, check


DEVICE, HOST_NUMA = 1, 3
RW = 3
U64 = c.c_uint64
SIZE = 2 << 20
INVERT = bytes(reversed(range(256)))


class Location(c.Structure):
    _fields_ = [("type", c.c_int), ("id", c.c_int)]


class Properties(c.Structure):
    # CUmemAllocationProp, 64-bit CUDA ABI. Pinned, private, no special flags.
    _fields_ = [("type", c.c_int), ("export", c.c_int), ("location", Location),
                ("metadata", c.c_void_p), ("flags", c.c_ubyte * 8)]


class Access(c.Structure):
    _fields_ = [("location", Location), ("flags", c.c_int)]


def properties(tier):
    return Properties(1, 0, Location(tier, 0))


class Cuda:
    """Single issuer, one isolated primary context, GPU 0 and NUMA node 0."""
    def __init__(self, stack, size=SIZE):
        if size not in (SIZE, 128 << 20):
            raise ValueError("expected a 2 or 128 MiB block")
        self.size = size
        if c.sizeof(c.c_void_p) != 8:
            raise RuntimeError("requires 64-bit Python")
        if os.name == "nt":
            c.windll.kernel32.SetErrorMode(0x8003)
            d = c.WinDLL("nvcuda.dll")
        else:
            d = c.CDLL("libcuda.so.1")
        self.d = d
        check(d.cuInit, 0)
        for tier in (DEVICE, HOST_NUMA):
            gran = c.c_size_t()
            check(d.cuMemGetAllocationGranularity, c.byref(gran), c.byref(properties(tier)), 0)
            if not gran.value or self.size % gran.value:
                raise RuntimeError(f"{size} byte mapping unsupported")
        ctx, module, self.kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
        check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
        stack.callback(check, d.cuDevicePrimaryCtxRelease_v2, 0)
        check(d.cuCtxSetCurrent, ctx)
        stack.callback(check, d.cuCtxSetCurrent, c.c_void_p())
        check(d.cuModuleLoadData, c.byref(module), PTX)
        stack.callback(check, d.cuModuleUnload, module)
        check(d.cuModuleGetFunction, c.byref(self.kernel), module, b"invert")
        # Two consecutive client mappings and a private staging address.
        self.base = U64()
        check(d.cuMemAddressReserve, c.byref(self.base), U64(3 * self.size), U64(), U64(), U64())
        stack.callback(check, d.cuMemAddressFree, self.base, U64(3 * self.size))
        self.params = (c.c_void_p * 1)(c.addressof(self.base))

    def device(self):
        name, version = c.create_string_buffer(128), c.c_int()
        check(self.d.cuDeviceGetName, name, len(name), 0)
        check(self.d.cuDriverGetVersion, c.byref(version))
        return {"gpu": name.value.decode(), "cuda_driver_api": version.value}

    def address(self, i):
        return U64(self.base.value + i * self.size)

    def create(self, tier):
        handle = U64()
        check(self.d.cuMemCreate, c.byref(handle), U64(self.size), c.byref(properties(tier)), U64())
        return handle

    def release(self, handle):
        check(self.d.cuMemRelease, handle)

    def map(self, i, handle, tier):
        d, addr = self.d, self.address(i)
        check(d.cuMemMap, addr, U64(self.size), U64(), handle, U64())
        try:
            desc = Access(Location(DEVICE, 0), RW)
            check(d.cuMemSetAccess, addr, U64(self.size), c.byref(desc), U64(1))
            flags, actual, props = U64(), U64(), Properties()
            check(d.cuMemGetAccess, c.byref(flags), c.byref(desc.location), addr)
            check(d.cuMemRetainAllocationHandle, c.byref(actual), addr)
            try:
                check(d.cuMemGetAllocationPropertiesFromHandle, c.byref(props), actual)
                if (flags.value, props.location.type, props.location.id) != (RW, tier, 0):
                    raise RuntimeError("unexpected mapping or access rights")
            finally:
                self.release(actual)
        except BaseException:
            self.unmap(i)
            raise

    def unmap(self, i):
        check(self.d.cuMemUnmap, self.address(i), U64(self.size))

    def drain(self):
        check(self.d.cuCtxSynchronize)

    def copy(self, dst, src):
        check(self.d.cuMemcpyDtoD_v2, self.address(dst), self.address(src), U64(self.size))
        self.drain()

    def upload(self, data):
        check(self.d.cuMemcpyHtoD_v2, self.base, data, U64(len(data)))
        self.drain()

    def read(self, i):
        out = c.create_string_buffer(self.size)
        check(self.d.cuMemcpyDtoH_v2, out, self.address(i), U64(self.size))
        return out.raw

    def invert(self, length):
        check(self.d.cuLaunchKernel, self.kernel, length // 1024, 1, 1, 256, 1, 1, 0,
              c.c_void_p(), self.params, c.c_void_p())
        self.drain()


class Block:
    """Keep the old handle until the new mapping is validated at the client VA."""
    def __init__(self, api, stack, index):
        self.api, self.index = api, index
        self.tier = DEVICE
        self.handle = api.create(DEVICE)
        self.mapped = False
        stack.callback(self.close)
        api.map(index, self.handle, DEVICE)
        self.mapped = True

    def close(self):
        try:
            if self.mapped:
                self.api.unmap(self.index)
        finally:
            self.api.release(self.handle)

    def move(self, target):
        a, i, scratch = self.api, self.index, 2
        if target not in (DEVICE, HOST_NUMA):
            raise ValueError("unknown memory tier")
        if not self.mapped:
            raise RuntimeError("missing original mapping")
        if target == self.tier:
            return 0
        a.drain()
        new = a.create(target)
        try:
            a.map(scratch, new, target)
            try:
                a.copy(scratch, i)
                expected = a.read(i)
                if a.read(scratch) != expected:
                    raise RuntimeError("copy mismatch")
            finally:
                a.unmap(scratch)
            # No submissions, including from other threads, in this interval.
            a.unmap(i)
            self.mapped = False
            try:
                a.map(i, new, target)
                self.mapped = True
                if a.read(i) != expected:
                    raise RuntimeError("remap mismatch")
            except BaseException:
                if self.mapped:
                    a.unmap(i)
                    self.mapped = False
                a.map(i, self.handle, self.tier)
                self.mapped = True
                raise
        except BaseException:
            a.release(new)
            raise
        old, self.handle, self.tier = self.handle, new, target
        a.release(old)
        return SIZE


def trial(api, mixed):
    with ExitStack() as stack:
        hot, cold = [Block(api, stack, i) for i in range(2)]
        data = hashlib.shake_256(b"VRAMShift mixed residency v1").digest(2 * SIZE)
        api.upload(data)
        digest = hashlib.sha256()
        saved, restored, remote, checks = 0, 0, 0, 0

        def verify():
            nonlocal checks
            actual = api.read(0) + api.read(1)
            if actual != data:
                raise RuntimeError("kernel or migration changed client data")
            digest.update(actual)
            checks += 1

        # In the middle turn the kernel unexpectedly writes the cold half.
        # The next turn parks the hot half again before the final promotion.
        for length in (SIZE, 2 * SIZE, SIZE):
            saved += hot.move(HOST_NUMA) + cold.move(HOST_NUMA)
            restored += hot.move(DEVICE)
            if not mixed:
                restored += cold.move(DEVICE)
            api.invert(length)
            data = data[:length].translate(INVERT) + data[length:]
            if cold.tier == HOST_NUMA and length > SIZE:
                remote += length - SIZE
            verify()
        final_restore = cold.move(DEVICE)
        verify()
        return {"park_bytes": saved, "pre_launch_restore_bytes": restored,
                "final_promotion_bytes": final_restore, "remote_kernel_span_bytes": remote,
                "full_buffer_checks": checks, "trace_sha256": digest.hexdigest()}


def compare(api):
    control = trial(api, False)
    mixed = trial(api, True)
    if control["trace_sha256"] != mixed["trace_sha256"]:
        raise RuntimeError("different output history")
    return {"chunk_bytes": SIZE, "full_restore": control, "mixed": mixed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="run a 4 MiB mixed-mapping test on GPU 0")
    if parser.parse_args().run:
        with ExitStack() as resources:
            api = Cuda(resources)
            report = {**api.device(), "result": compare(api)}
        print(json.dumps(report, indent=2))
    else:
        parser.print_help()
