"""Opt-in thread placement for one disposable Windows benchmark child."""
import ctypes
import sys
from contextlib import ExitStack

if __package__:
    from .cache_layout import cache_sets
else:
    from cache_layout import cache_sets


def plan(groups, eligible, samples, mode):
    """Rank stable busy threads by CPU work. Reserve a cache for the startup leader if possible."""
    caches = sorted(sorted(g & eligible) for g in groups if g & eligible)
    if sorted(i for g in caches for i in g) != sorted(eligible):
        raise ValueError("Expected a partition of eligible CPUs")
    if mode not in ("fixed", "hint", "isolate", "split"):
        raise ValueError("Unknown layout")
    busy = [tid for tid, (initial, load) in samples.items() if load >= 0.35]
    if not 2 <= len(busy) <= len(eligible):
        raise ValueError("No stable busy cohort within budget")
    leader = max(busy, key=lambda tid: (samples[tid][0], -tid))
    rest = sorted((tid for tid in busy if tid != leader), key=lambda tid: (-samples[tid][1], tid))
    if mode in ("isolate", "split"):
        spare = min(caches, key=len)
        available = set(eligible) - set(spare)
        if len(rest) > len(available):
            raise ValueError("Not enough cores to isolate the leader")
        if mode == "split":
            return [(leader, spare)] + [(tid, sorted(available)) for tid in rest]
        caches.remove(spare)
        order = [spare[0]]
    else:
        order = []
    order.extend(i for _, i in sorted((rank, cpu) for group in caches for rank, cpu in enumerate(group)))
    return [(tid, [cpu]) for tid, cpu in zip([leader, *rest], order)]


def snapshot(child):
    import psutil
    if child.poll() is not None:
        raise RuntimeError("Worker exited")
    return {t.id: t.user_time + t.system_time for t in psutil.Process(child.pid).threads()}


def place(child, before, elapsed, mode):
    import psutil
    if sys.platform != "win32" or elapsed < 0.1:
        raise ValueError("Requires a Windows worker and a meaningful warmup")
    after = snapshot(child)
    samples = {k: (before[k], (after[k] - before[k]) / elapsed) for k in before.keys() & after.keys()}
    eligible = set(psutil.Process(child.pid).cpu_affinity())
    layout = plan(cache_sets(eligible), eligible, samples, mode)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle, uint, mask = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t

    def bind(name, result, *args):
        f = getattr(kernel, name)
        f.argtypes, f.restype = args, result
        return f

    open_thread = bind("OpenThread", handle, uint, ctypes.c_int, uint)
    owner = bind("GetProcessIdOfThread", uint, handle)
    close = bind("CloseHandle", ctypes.c_int, handle)
    pin = bind("SetThreadAffinityMask", mask, handle, mask)
    prefer = bind("SetThreadIdealProcessor", uint, handle, uint)
    # SET_INFORMATION for affinity or ideal CPU, QUERY_LIMITED_INFORMATION for PID.
    thread_set_information, thread_query_limited_information = 0x0020, 0x0800
    with ExitStack() as stack:
        threads = []
        for tid, cpus in layout:
            h = open_thread(thread_set_information | thread_query_limited_information, 0, tid)
            if not h:
                raise ctypes.WinError(ctypes.get_last_error())
            stack.callback(close, h)
            if owner(h) != child.pid or child.poll() is not None:
                raise RuntimeError("Unexpected thread owner")
            threads.append((h, cpus))
        for h, cpus in threads:
            if mode == "hint":
                if prefer(h, cpus[0]) == 0xffffffff:
                    raise ctypes.WinError(ctypes.get_last_error())
            elif not pin(h, sum(1 << cpu for cpu in cpus)):
                raise ctypes.WinError(ctypes.get_last_error())
    return dict(mode=mode, cpus=[cpus for _, cpus in layout],
                warm_cpu_percent=[round(100 * samples[t][1], 1) for t, _ in layout])
