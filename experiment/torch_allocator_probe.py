"""An optional Linux test using an existing PyTorch installation and CUDA runtime."""
import ctypes
import hashlib
import json
import os
import time

import torch


def kind(tensor):
    major = torch.version.cuda.split(".", 1)[0]
    library = ctypes.CDLL("libcudart.so." + major, mode=os.RTLD_NOLOAD)
    attributes = (ctypes.c_int * 64)()
    rc = library.cudaPointerGetAttributes(attributes, ctypes.c_void_p(tensor.data_ptr()))
    if rc:
        raise RuntimeError(f"CUDA pointer query failed with status {rc}")
    return attributes[0]


def main():
    torch.set_num_threads(1)
    source = torch.arange(1 << 24, dtype=torch.int32, device="cuda")
    out = torch.empty_like(source)
    types = [kind(t) for t in (source, out)]
    torch.add(source, 1, out=out)
    torch.cuda.synchronize()
    start = time.perf_counter()
    for i in range(32):
        torch.add(source, i, out=out)
    torch.cuda.synchronize()
    elapsed = time.perf_counter() - start
    actual = out.cpu()
    expected = torch.arange(source.numel(), dtype=torch.int32) + 31
    if not torch.equal(actual, expected):
        raise RuntimeError("Tensor output mismatch")
    print(json.dumps(dict(torch=str(torch.__version__), types=types, ms=round(elapsed * 1000, 3),
                          output_sha256=hashlib.sha256(actual.numpy()).hexdigest())))


if __name__ == "__main__":
    main()
