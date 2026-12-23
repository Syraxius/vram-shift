"""Exercise a Windows development kit on an idle GPU with a disposable CUDA client."""
import ctypes as c
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from driver_client import PTX, check


def require(condition, problem):
    if not condition:
        raise RuntimeError(problem)


def client():
    d = c.WinDLL("nvcuda.dll")
    ctx, module, kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    check(d.cuModuleLoadData, c.byref(module), PTX)
    check(d.cuModuleGetFunction, c.byref(kernel), module, b"invert")
    slots = {}
    for turn in range(4):
        for i in list(slots):
            if (i + turn) % 3 == 0:
                check(d.cuMemFree_v2, slots.pop(i)[0])
        for i in range(96):
            if i in slots:
                continue
            p = c.c_uint64()
            n = (5 + (i + turn) % 17) * 1024
            data = bytes((j + 19*i + turn) % 256 for j in range(256)) * (n//256)
            check(d.cuMemAlloc_v2, c.byref(p), c.c_size_t(n))
            check(d.cuMemcpyHtoD_v2, p, data, c.c_size_t(n))
            slots[i] = p, data
        for i, (p, data) in slots.items():
            args = (c.c_void_p * 1)(c.addressof(p))
            check(d.cuLaunchKernel, kernel, len(data)//1024, 1, 1, 256, 1, 1,
                  0, c.c_void_p(), args, c.c_void_p())
            slots[i] = p, data.translate(bytes(reversed(range(256))))
        check(d.cuCtxSynchronize)
        print("idle", flush=True)
        require(input() == "check", "unexpected client command")
        for p, expected in slots.values():
            out = c.create_string_buffer(len(expected))
            check(d.cuMemcpyDtoH_v2, out, p, c.c_size_t(len(expected)))
            require(out.raw == expected, "wrong kernel output after restore")
    for p, _ in slots.values():
        check(d.cuMemFree_v2, p)
    print("freed", flush=True)
    require(input() == "exit", "missing cleanup")
    check(d.cuModuleUnload, module)
    check(d.cuDevicePrimaryCtxRelease_v2, 0)


def smoke(kit, flags):
    import msvcrt
    from contextlib import ExitStack
    dll = (kit / "build" / "nvsb-apps.dll").resolve(strict=True)
    exe = Path(sys.executable).resolve(strict=True)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("NVSB_")}
    with ExitStack() as stack:
        read, write = os.pipe()
        replies, send = os.pipe()
        writer = stack.enter_context(os.fdopen(write, "wb", 0))
        reader = stack.enter_context(os.fdopen(replies, "rb", 0))
        with os.fdopen(read, "rb"), os.fdopen(send, "wb"):
            handles = [msvcrt.get_osfhandle(fd) for fd in (read, send)]
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            options = subprocess.STARTUPINFO()
            options.lpAttributeList = {"handle_list": handles}
            env.update(CUDA_INJECTION64_PATH=str(dll), NVSB_APP_TARGET=str(exe),
                       NVSB_TILES=str(flags), NVSB_CAP_MIB="512", NVSB_LAB_SAVE="1",
                       NVSB_REPORT_V2="1", NVSB_ADAPTIVE="1",
                       NVSB_READ=str(handles[0]), NVSB_WRITE=str(handles[1]))
            child = stack.enter_context(subprocess.Popen(
                [str(exe), "-B", str(Path(__file__).resolve()), "--client"],
                startupinfo=options, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                text=True, creationflags=subprocess.CREATE_NO_WINDOW))
        timer = threading.Timer(60, child.kill)
        timer.start()
        stack.callback(timer.cancel)
        stack.callback(lambda: child.kill() if child.poll() is None else None)

        def expect(kind, command=None):
            if command:
                writer.write((command + "\n").encode())
            line = reader.readline().decode().strip()
            require(line.split()[:1] == [kind], f"expected {kind}, got {line!r}")
            return [int(v) for v in line.split()[1:]]

        expect("ready")
        expect("need")
        expect("restored", "restore 1")
        expect("opened", "open 1")
        for epoch in range(1, 5):
            require(child.stdout.readline().strip() == "idle", "client stalled")
            for _ in range(100):
                writer.write(f"pause {epoch}\n".encode())
                fields = reader.readline().decode().split()
                if fields[:1] != ["busy"]:
                    break
                time.sleep(.01)
            require(fields[:2] == ["drained", str(epoch)], f"pause failed {fields}")
            mappings = int(fields[2])
            require(0 < mappings < 96 if flags else mappings == 96, "unexpected mapping count")
            expect("copied", f"copy {epoch}")
            expect("parked", f"unmap {epoch}")
            expect("restored", f"restore {epoch+1}")
            expect("opened", f"open {epoch+1}")
            child.stdin.write("check\n")
            child.stdin.flush()
        require(child.stdout.readline().strip() == "freed", "client cleanup")
        require(expect("status", "status 5")[1:4] == [0, 0, 0], "unreleased allocation")
        child.stdin.write("exit\n")
        child.stdin.flush()
        require(child.wait(timeout=10) == 0, "client exit")
        print(f"PASS flags {flags}, four pauses, 384 verified kernel outputs")


if __name__ == "__main__":
    if sys.argv[1:] == ["--client"]:
        client()
    elif os.name == "nt" and len(sys.argv) == 2:
        for options in (0, 512, 512 + 64 + 256 + 14):
            smoke(Path(sys.argv[1]), options)
    else:
        raise SystemExit("Usage on Windows: python compact_smoke.py KIT_DIRECTORY")
