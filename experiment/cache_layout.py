"""Development launcher for a fixed CPU budget distributed across shared L2 caches."""
import argparse
import ctypes
import json
from pathlib import Path
import struct
import subprocess
import sys


def cpu_list(spec):
    result = set()
    for part in spec.strip().split(","):
        a, sep, b = part.partition("-")
        start, end = int(a), int(b if sep else a)
        if not 0 <= start <= end < 65536:
            raise ValueError("Invalid CPU range")
        result.update(range(start, end + 1))
    return result


def windows_masks(buf):
    """Parse x64 SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX RelationCache records."""
    masks = set()
    pos = 0
    while pos < len(buf):
        if len(buf) - pos < 8:
            raise ValueError("Incomplete topology header")
        kind, size = struct.unpack_from("<II", buf, pos)
        if kind != 2 or not 56 <= size <= len(buf) - pos:
            raise ValueError("Unexpected cache record")
        level, cache_type, count, bits, group = struct.unpack_from("<B7xI18xHQH", buf, pos + 8)
        if group or count > 1:
            raise ValueError("Only one Windows processor group is supported")
        if level == 2 and cache_type in (0, 2):
            masks.add(frozenset(i for i in range(64) if bits & (1 << i)))
        pos += size
    return masks


def windows_cores(buf):
    """Map an available Windows CPU set to its node, physical core and class."""
    pos, cpus = 0, {}
    while pos < len(buf):
        if len(buf) - pos < 8:
            raise ValueError("Truncated CPU set")
        size, kind = struct.unpack_from("<II", buf, pos)
        if not 8 <= size <= len(buf) - pos:
            raise ValueError("Invalid CPU set length")
        if kind == 0:
            if size < 20:
                raise ValueError("Truncated CPU set payload")
            group, logical, core, _, node, level, flags = struct.unpack_from("<H6B", buf, pos + 12)
            if group or logical in cpus:
                raise ValueError("Expected one Windows processor group")
            # Exclude cores reserved for another process.
            cpus[logical] = (node, core, level, flags & 6 != 2)
        pos += size
    return cpus


def cpu_inventory(allowed):
    if sys.platform == "win32":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        read = kernel.GetSystemCpuSetInformation
        dword = ctypes.c_uint32
        read.argtypes = [ctypes.c_void_p, dword, ctypes.POINTER(dword), ctypes.c_void_p, dword]
        n = dword()
        read(None, 0, ctypes.byref(n), None, 0)
        if not n.value:
            raise OSError("Cannot size CPU inventory")
        buf = ctypes.create_string_buffer(n.value)
        if not read(buf, n, ctypes.byref(n), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return windows_cores(buf.raw[:n.value])
    if sys.platform != "linux":
        raise ValueError("Requires Windows or Linux")
    inventory = {}
    for cpu in allowed:
        root = Path(f"/sys/devices/system/cpu/cpu{cpu}")
        peers = cpu_list((root / "topology/thread_siblings_list").read_text())
        nodes = list(root.glob("node[0-9]*"))
        node = int(nodes[0].name[4:]) if nodes else 0
        capacity = root / "cpu_capacity"
        if not capacity.exists():
            raise ValueError("No Linux CPU capacity data. Use --eligible with equivalent CPUs.")
        inventory[cpu] = (node, min(peers), int(capacity.read_text()), True)
    return inventory


def select_cores(inventory, allowed, kind, count):
    """Pick at most one hardware thread per core, all on the same NUMA node."""
    if not allowed <= inventory.keys():
        raise ValueError("CPU inventory does not cover the current affinity mask")
    levels = sorted({level for _, _, level, _ in inventory.values()})
    if len(levels) < 2:
        raise ValueError("No distinct core classes reported. Use --eligible with equivalent CPUs.")
    target = {"efficiency": levels[0], "performance": levels[-1]}[kind]
    by_node = {}
    for logical in sorted(allowed):
        node, core, level, usable = inventory[logical]
        if level == target and usable:
            by_node.setdefault(node, {}).setdefault(core, logical)
    eligible = max(by_node.values(), key=len, default={})
    if not 1 <= count <= len(eligible):
        raise ValueError("Too few eligible physical cores in a single NUMA node")
    return set(eligible.values())


def cache_sets(eligible):
    if sys.platform == "win32":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        if ctypes.sizeof(ctypes.c_void_p) != 8 or kernel.GetActiveProcessorGroupCount() != 1:
            raise ValueError("Requires 64-bit Windows with one processor group")
        read = kernel.GetLogicalProcessorInformationEx
        read.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        n = ctypes.c_uint32()
        if read(2, None, ctypes.byref(n)) or ctypes.get_last_error() != 122:
            raise OSError("Cannot size Windows cache topology")
        buf = ctypes.create_string_buffer(n.value)
        if not read(2, buf, ctypes.byref(n)):
            raise ctypes.WinError(ctypes.get_last_error())
        return windows_masks(buf.raw[:n.value])
    if sys.platform == "linux":
        masks = set()
        for cpu in eligible:
            root = Path(f"/sys/devices/system/cpu/cpu{cpu}/cache")
            for cache in root.glob("index*"):
                if ((cache / "level").read_text().strip() == "2"
                        and (cache / "type").read_text().strip() in ("Data", "Unified")):
                    masks.add(frozenset(cpu_list((cache / "shared_cpu_list").read_text())))
        return masks
    raise ValueError("Requires Windows or Linux")


def spread(masks, eligible, count):
    """Use each available cache once before taking a second CPU from any cache."""
    if not 0 < count <= len(eligible):
        raise ValueError("CPU count outside the eligible set")
    groups = sorted(sorted(mask & eligible) for mask in masks if mask & eligible)
    if sorted(cpu for group in groups for cpu in group) != sorted(eligible):
        raise ValueError("Missing or overlapping L2 groups")
    order = sorted((index, cpu) for group in groups for index, cpu in enumerate(group))
    return sorted(cpu for _, cpu in order[:count])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--eligible", type=cpu_list,
                       help="Allowed logical CPUs of the same class, e.g. 0-3,8-11")
    group.add_argument("--core-class", choices=("efficiency", "performance"),
                       help="Choose one hardware thread per physical core on a hybrid CPU")
    parser.add_argument("--count", required=True, type=int)
    parser.add_argument("--first", action="store_true", help="Baseline with the first N eligible CPUs")
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="Omit to preview, or use -- COMMAND [ARGS]")
    args = parser.parse_args()
    import psutil
    proc = psutil.Process()
    allowed = set(proc.cpu_affinity())
    try:
        if args.core_class:
            args.eligible = select_cores(cpu_inventory(allowed), allowed, args.core_class, args.count)
        if not args.eligible <= allowed:
            parser.error("Eligible CPUs exceed the launcher's affinity")
        masks = cache_sets(args.eligible)
        choice = spread(masks, args.eligible, args.count)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.first:
        choice = sorted(args.eligible)[:args.count]
    summary = dict(cpus=choice, l2_groups=sum(bool(group.intersection(choice)) for group in masks))
    if not args.cmd:
        print(json.dumps(summary))
        return 0
    if args.cmd[0] != "--" or len(args.cmd) < 2:
        parser.error("Use -- before the application command")
    # Set only this disposable launcher. Its new child inherits the selection.
    proc.cpu_affinity(choice)
    if sorted(proc.cpu_affinity()) != choice:
        raise RuntimeError("Unexpected effective affinity")
    print(json.dumps(summary), file=sys.stderr, flush=True)
    return subprocess.run(args.cmd[1:]).returncode


if __name__ == "__main__":
    sys.exit(main())
