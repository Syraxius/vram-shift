"""Check exact integer affine dot products on eight Qwen3 4B Q4_K matrices."""
import argparse
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import random
import statistics
import struct
import sys

DIGEST = '7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5'
# Byte offsets of blk.{0..7}.ffn_gate.weight in this exact GGUF.
OFFSETS = (360893696, 424782080, 488670464, 552558848, 609350912, 666142976, 730031360, 786823424)
ROWS = 9728
K = 10
BLOCK = 144
WIDTHS = (1, 2, 4, 8)
LANES = dict(lanes8=8, lanes4=4, lanes2=2, striped=1, digits=1)
VARIANTS = {f"{v}_{n}": (v, lanes, n) for n in WIDTHS for v, lanes in LANES.items()}
VARIANTS.update(lanes1_1=('lanes1', 1, 1), direct_digits_1=('direct_digits', 1, 1))


def reference(block, xs):
    """Independent scalar decode of 8 groups of 32. Keep integer terms exact."""
    if len(block) != BLOCK or len(xs) != 256:
        raise ValueError("Expected one full affine block")
    h = block[4:16]
    a = c0 = 0
    for g in range(8):
        if g < 4:
            scale, offset = h[g] & 63, h[g+4] & 63
        else:
            scale = (h[g+4] & 15) + ((h[g-4] >> 6) << 4)
            offset = (h[g+4] >> 4) + ((h[g] >> 6) << 4)
        for j in range(32):
            x = xs[32*g+j]
            x = x - 256 if x >= 128 else x
            w = (block[16+32*(g//2)+j] >> (4*(g%2))) & 15
            a += x * w * scale
            c0 += x * offset
    return a, c0


def compile_ptx(path, library):
    source = Path(__file__).with_suffix('.cu').read_bytes()
    dll = c.WinDLL(str(library)) if os.name == 'nt' else c.CDLL(str(library))
    prog = c.c_void_p()
    if dll.nvrtcCreateProgram(c.byref(prog), source, b'block_math.cu', 0, None, None):
        raise RuntimeError("NVRTC create failed")
    try:
        opts = (c.c_char_p*2)(b'--gpu-architecture=compute_89', b'--std=c++17')
        if dll.nvrtcCompileProgram(prog, len(opts), opts):
            n = c.c_size_t()
            dll.nvrtcGetProgramLogSize(prog, c.byref(n))
            log = c.create_string_buffer(n.value)
            dll.nvrtcGetProgramLog(prog, log)
            raise RuntimeError(log.value.decode())
        n = c.c_size_t()
        if dll.nvrtcGetPTXSize(prog, c.byref(n)):
            raise RuntimeError("NVRTC size failed")
        code = c.create_string_buffer(n.value)
        if dll.nvrtcGetPTX(prog, code):
            raise RuntimeError("NVRTC compile failed")
        path.write_bytes(code.value)
    finally:
        dll.nvrtcDestroyProgram(c.byref(prog))


def run(path, model, depth, seed, reuse):
    from auto_zero_test import check, create, ptr
    if os.getenv("CUDA_INJECTION64_PATH") or c.sizeof(ptr) != 8:
        raise RuntimeError("Use a clean 64-bit shell without injection")
    matrices = OFFSETS[:depth]
    with model.open('rb') as src:
        digest = hashlib.sha256()
        for buf in iter(lambda: src.read(4 << 20), b''):
            digest.update(buf)
        if digest.hexdigest() != DIGEST:
            raise ValueError("Unexpected model for the fixed offsets")
        parts = []
        for pos in matrices:
            src.seek(pos)
            parts.append(src.read(ROWS*K*BLOCK))
        weights = b''.join(parts)
        del parts
    blocks = ROWS*K*depth
    code = path.read_bytes()
    d = c.WinDLL('nvcuda.dll') if os.name == 'nt' else c.CDLL('libcuda.so.1')
    check(d.cuInit, 0)
    ctx = create(d.cuDevicePrimaryCtxRetain, 0)
    check(d.cuCtxSetCurrent, ctx)
    mod = create(d.cuModuleLoadData, code)
    kernels = {name: create(d.cuModuleGetFunction, mod, name.encode())
               for name in ['plain', 'prepare', 'stripe', 'unstripe', *VARIANTS]}
    stream = create(d.cuStreamCreate, 1)
    start, stop = [create(d.cuEventCreate, 0) for _ in range(2)]

    def buffer(n):
        return create(d.cuMemAlloc_v2, c.c_size_t(n))

    def host(dev, n):
        temp = c.create_string_buffer(n)
        check(d.cuMemcpyDtoH_v2, temp, dev, c.c_size_t(n))
        return temp.raw

    def send(dev, data):
        # Host completion alone cannot order a pageable upload against
        # a nonblocking stream. Use the consumer stream and retain data.
        check(d.cuMemcpyHtoDAsync_v2, dev, data, c.c_size_t(len(data)), stream)
        check(d.cuStreamSynchronize, stream)

    raw, striped = buffer(len(weights)), buffer(len(weights))
    width = max(WIDTHS)
    values = 256*K*depth
    x, sums = buffer(width*values), buffer(width*48*K*depth)
    output_bytes = 8*blocks
    dest = buffer(width*output_bytes)
    send(raw, weights)

    # Keep each argument object alive for its array of CUDA argument pointers.
    keep = []

    def call(name, grid, threads, *inputs):
        keep.extend(inputs)
        args = (ptr*len(inputs))(*[c.addressof(v) for v in inputs])
        return kernels[name], grid, 1, 1, threads, 1, 1, 0, stream, args, None

    def operation(name, slot=0):
        kind, lanes, n = VARIANTS[name]
        w = striped if kind in ('striped', 'digits') else raw
        reduce = 'prepare' if kind.endswith('digits') else 'plain'
        xs = ptr(x.value + values*slot)
        sx = ptr(sums.value + 48*K*depth*slot)
        output = ptr(dest.value + output_bytes*slot)
        return [call(reduce, n*K*depth, 8, xs, sx),
                call(name, lanes*blocks//128, 128, w, xs, sx, output)]

    pack = [call("stripe", blocks//128, 128, raw, striped)]
    plans = {name: (n, operation(name)) for name, (_, _, n) in VARIANTS.items()}
    for n in WIDTHS[1:]:
        for name in ('lanes8', 'striped', 'digits'):
            plans[f'separate_{name}_{n}'] = (n, [op for slot in range(n)
                                                 for op in operation(name + '_1', slot)])

    def launch(plan):
        for op in plan:
            check(d.cuLaunchKernel, *op)

    def check_result(name, size, expected):
        check(d.cuStreamSynchronize, stream)
        if host(dest, size) != expected[:size]:
            raise ValueError(f"{name} differs from control")

    launch(pack)
    check(d.cuStreamSynchronize, stream)
    restored = buffer(len(weights))
    launch([call("unstripe", blocks//128, 128, striped, restored)])
    check(d.cuStreamSynchronize, stream)
    if host(restored, len(weights)) != weights:
        raise ValueError("Repacking changed weights or scales")
    check(d.cuMemFree_v2, restored)
    rng = random.Random(seed)
    digests = []
    for activations in (b''.join(bytes([v])*values for v in (128, 127, 0, 1, 255, 64, 192, 4)),
                        bytes([0, 255, 127, 128])*(width*values//4),
                        rng.randbytes(width*values)):
        send(x, activations)
        launch(plans[f'separate_lanes8_{width}'][1])
        check(d.cuStreamSynchronize, stream)
        expected = host(dest, width*output_bytes)
        digests.append(hashlib.sha256(expected).hexdigest())
        for i in [0, blocks-1, blocks, width*blocks-1] + rng.sample(range(width*blocks), 512):
            k = i//(ROWS*K)*K + i%K
            got = struct.unpack_from('<ii', expected, i*8)
            j = i % blocks
            ref = reference(weights[j*BLOCK:(j+1)*BLOCK], activations[256*k:256*(k+1)])
            if got != ref:
                raise ValueError((i, got, ref))
        for name, (n, plan) in plans.items():
            check(d.cuMemsetD8Async, dest, 0x7f, c.c_size_t(n*output_bytes), stream)
            launch(plan)
            check_result(name, n*output_bytes, expected)

    # Capture repeated operations to remove Python submission gaps. Count
    # the activation reduction every time, including the direct controls.
    graphs = {}
    if reuse:
        # One layout conversion, followed by 128 single inputs. Cycle
        # through all eight vectors. No simultaneous products in this pass.
        count = 128
        plans = {v: plans[f'separate_{v}_{width}'] for v in ('lanes8', 'striped', 'digits')}
    else:
        count = 12
        plans['stripe'] = (0, pack)
    for name, (n, plan) in plans.items():
        if n:
            check(d.cuMemsetD8Async, dest, 0x7f, c.c_size_t(n*output_bytes), stream)
            check(d.cuStreamSynchronize, stream)
        check(d.cuStreamBeginCapture_v2, stream, 1)
        if reuse and name != 'lanes8':
            launch(pack)
        for _ in range(count//width if reuse else count):
            launch(plan)
        graph = ptr()
        check(d.cuStreamEndCapture, stream, c.byref(graph))
        graphs[name] = create(d.cuGraphInstantiateWithFlags, graph, c.c_uint64(0))
        check(d.cuGraphDestroy, graph)
        check(d.cuGraphLaunch, graphs[name], stream)
        if n:
            check_result(name, n*output_bytes, expected)
        else:
            check(d.cuStreamSynchronize, stream)

    def timed(name):
        check(d.cuEventRecord, start, stream)
        check(d.cuGraphLaunch, graphs[name], stream)
        check(d.cuEventRecord, stop, stream)
        check(d.cuEventSynchronize, stop)
        elapsed = c.c_float()
        check(d.cuEventElapsedTime, c.byref(elapsed), start, stop)
        return round(elapsed.value*1000/count, 3)

    times = {name: [] for name in graphs}
    order = list(times)
    for name in order:
        timed(name)
    for _ in range(5):
        rng.shuffle(order)
        for sequence in (order, reversed(order)):
            for name in sequence:
                times[name].append(timed(name))
    for graph in graphs.values():
        check(d.cuGraphExecDestroy, graph)
    for device in (raw, striped, x, sums, dest):
        check(d.cuMemFree_v2, device)
    for event in (start, stop):
        check(d.cuEventDestroy_v2, event)
    check(d.cuStreamDestroy_v2, stream)
    check(d.cuModuleUnload, mod)
    check(d.cuDevicePrimaryCtxRelease_v2, 0)
    return dict(platform=sys.platform, seed=seed, ptx=hashlib.sha256(code).hexdigest(), model=DIGEST,
                matrices=depth, blocks=blocks, graph_repeats=count, digests=digests, samples_us=times,
                median_us={k: round(statistics.median(v), 3) for k, v in times.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ptx', type=Path, required=True, help='Trusted local PTX path')
    parser.add_argument('--nvrtc', type=Path, help='Compile the PTX before running')
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--matrices', type=int, choices=[1, 8], default=8)
    parser.add_argument('--seed', type=int, default=12345)
    parser.add_argument('--reuse', action='store_true', help='Include one conversion per 128 uses')
    cfg = parser.parse_args()
    if cfg.nvrtc:
        compile_ptx(cfg.ptx, cfg.nvrtc)
    print(json.dumps(run(cfg.ptx, cfg.model, cfg.matrices, cfg.seed, cfg.reuse)))
