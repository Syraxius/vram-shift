"""Maintainer tool. Emit the SysV AMD64 argument classes for CUDA's public C ABI.

    python3 experiment/cuda_abi.py /path/to/cuda/include > experiment/cuda_abi.inc

Only the checked-in output is needed to build. No vendor headers at runtime.
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def signatures(include):
    source = "#define __CUDA_API_VERSION_INTERNAL\n#include <cuda.h>\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        cmd = ["cc", "-I", str(include), "-x", "c", "-"]
        header = subprocess.check_output(cmd + ["-E", "-P"], input=source, text=True)
        funcs = {}
        for name, args in re.findall(r"\bCUresult\s+(cu[A-Z]\w+)\s*\(([^;()]*)\)\s*;", header):
            types = []
            for arg in args.split(","):
                if arg.strip() in ("", "void"):
                    continue
                t = re.sub(r"\w+\s*$", "", arg).strip()
                if not re.fullmatch(r"[\w\s*]+", t):
                    raise ValueError((name, arg))
                types.append(t)
            if name in funcs and types != funcs[name]:
                raise ValueError(name)
            funcs[name] = types
        probe = source + '#include <stdio.h>\nint main(void) {\n'
        names = sorted(set(t for args in funcs.values() for t in args))
        for t in names:
            probe += f'printf("%d %zu\\n", __builtin_classify_type(*({t} *)0), sizeof({t}));\n'
        subprocess.run(cmd + ["-o", root / "types"], input=probe+"}\n", text=True, check=True)
        facts = subprocess.check_output([root/"types"], text=True).splitlines()
        abi = {}
        for t, fact in zip(names, facts, strict=True):
            if fact == "12 64" and t in ("CUipcEventHandle", "CUipcMemHandle"):
                abi[t] = "Block"
            elif fact == "12 8" and t == "CUmemLocation":
                abi[t] = "W"
            else:
                abi[t] = {"1 1": "B", "1 2": "H", "1 4": "U", "1 8": "W", "5 8": "P", "8 4": "F"}[fact]
    return {k: [abi[t] for t in v] for k, v in funcs.items()}


if __name__ == "__main__":
    include = Path(sys.argv[1])
    functions = signatures(include)
    version = int(re.search(r"#define CUDA_VERSION\s+(\d+)", (include / "cuda.h").read_text())[1])
    print(f"/* Generated with cuda_abi.py from the CUDA {version // 1000}.{version % 1000 // 10} public Driver API. */")
    for name, types in sorted(functions.items()):
        if name in ("cuGetProcAddress", "cuGetProcAddress_v2"):
            continue
        args = [f"a{i}" for i in range(len(types))]
        decl = ", ".join(f"{t} {a}" for t, a in zip(types, args)) or "void"
        macro = {"cuMemAlloc": "SIZED_API", "cuMemAlloc_v2": "SIZED_API",
                 "cuMemCreate": "VMM_API"}.get(name, "API")
        print(f"{macro}({name}, ({decl}), ({', '.join(args)}))")
