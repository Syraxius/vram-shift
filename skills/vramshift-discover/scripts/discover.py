"""Read-only, bounded discovery. No process inspection, network requests or execution."""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import stat

BINARIES = {
    "llama-server": ("llama.cpp", "llama"),
    "basalt": ("Basalt", "basalt"),
    "basalt-rtx40": ("Basalt", "basalt"),
    "comfyui": ("ComfyUI Desktop", None),
    "vllm": ("vLLM", None),
    "ollama": ("Ollama", None),
    "koboldcpp": ("KoboldCpp", None),
    "sd-cli": ("stable-diffusion.cpp", None),
}
SKIP = {"models", "output", "input", "logs", "venv", "node_modules", "site-packages",
        "custom_nodes", "cache", "__pycache__", "user", "temp", "target"}
MAX_DIRS = 1800
MAX_ENTRIES = 40000


def defaults():
    home = Path.home()
    roots = [home / s for s in ("Apps", "AI", "ComfyUI", "llama.cpp", "workspace",
                                "Applications", "Downloads/Apps", ".local/bin", ".local/opt")]
    if os.name == "nt":
        for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(key):
                base = Path(os.environ[key])
                roots.append(base / "Programs" if key == "LOCALAPPDATA" else base)
    else:
        roots.extend([Path("/opt"), Path("/usr/local/bin")])
    return roots


def local_entry(path, check):
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        return False
    try:
        info = path.lstat()
        return check(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False


def local_directory(path):
    return local_entry(path, stat.S_ISDIR)


def scan(roots, path=None, depth=5):
    found = {}
    visited = set()
    partial = False
    entries = 0

    def record(file, name, adapter):
        # Never treat an executable name as a trusted launch recipe.
        if not local_entry(file, stat.S_ISREG):
            return
        key = os.path.normcase(str(file))
        found[key] = dict(name=name, path=str(file), adapter_hint=adapter,
                          state="needs_launch_settings" if adapter else "integration_unverified")

    def binaries(folder):
        for stem, (name, adapter) in BINARIES.items():
            record(folder / (stem + (".exe" if os.name == "nt" else "")), name, adapter)

    if path:
        for item in path.split(os.pathsep):
            folder = Path(item.strip('"'))
            if local_directory(folder):
                binaries(folder)
    pending = deque((Path(root).absolute(), 0) for root in roots)
    while pending:
        folder, level = pending.popleft()
        if folder in visited or not local_directory(folder):
            continue
        if len(visited) >= MAX_DIRS or entries >= MAX_ENTRIES:
            partial = True
            break
        visited.add(folder)
        try:
            if local_directory(folder / "comfy"):
                record(folder / "main.py", "ComfyUI", "comfy")
            record(folder / "local_basalt.py", "Basalt bridge", "basalt")
            with os.scandir(folder) as listing:
                for entry in listing:
                    entries += 1
                    if entries > MAX_ENTRIES:
                        partial = True
                        break
                    name = entry.name.casefold()
                    if entry.is_dir(follow_symlinks=False):
                        if level < depth and not name.startswith(".") and name not in SKIP:
                            pending.append((Path(entry.path), level + 1))
                        continue
                    if os.name == "nt" and not name.endswith(".exe"):
                        continue
                    stem = name.removesuffix(".exe") if os.name == "nt" else name
                    if stem in BINARIES and entry.is_file(follow_symlinks=False):
                        record(Path(entry.path), *BINARIES[stem])
        except OSError:
            partial = True
    return dict(schema=1, partial=partial, folders=len(visited),
                candidates=sorted(found.values(), key=lambda row: (row["name"], row["path"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, action="append", help="Scan this folder only. Repeat for more.")
    args = parser.parse_args()
    print(json.dumps(scan(args.root or defaults(), None if args.root else os.environ.get("PATH"))))
