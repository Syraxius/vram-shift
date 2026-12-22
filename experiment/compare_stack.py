"""Developer Windows fixture for the user-facing stack checker. Uses an isolated catalog."""

import argparse
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from recipes import defaults

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--mode", choices=("native", "sequential", "interrupt"), required=True)
    parser.add_argument("--steps", type=int, nargs="+", default=[2])
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--barriers", action="store_true")
    parser.add_argument("--backing-file", type=Path, help="Exact local source for the managed LLM")
    parser.add_argument("--transfer", help="Windows per-row transfer options for disposable workers")
    parser.add_argument("--llm-memory", nargs=2, type=int, metavar=("VRAM_MIB", "HOST_MIB"),
                        help="Bound one shared LLM and enable the Windows host extension")
    args = parser.parse_args()
    if args.llm_memory and (args.mode == "native" or args.transfer or args.backing_file):
        parser.error("Test the host extension separately on a shared LLM")
    root = Path(os.environ["LOCALAPPDATA"]) / "VRAMShift-Dev" / ("pair-" + uuid4().hex)
    root.mkdir(parents=True)
    print("Local trial", root, flush=True)
    ctl = args.package.resolve() / "vramshiftctl.exe"
    env = dict(os.environ, LOCALAPPDATA=str(root))
    key = root / "pair.key"
    rows = []
    for adapter in ("llama", "comfy"):
        row = next(r for r in defaults() if r["Adapter"] == adapter)
        row.pop("Id", None)
        row["Standalone"] = args.mode == "native"
        if adapter == "llama":
            row["Variables"] = "\n".join(
                "LLAMA_API_KEY=@file:" + str(key) if line.startswith("LLAMA_API_KEY=") else line
                for line in row["Variables"].splitlines()
            )
            if args.llm_memory:
                budget, host = args.llm_memory
                row["BudgetMiB"] = str(budget)
                row["Variables"] += f"\nVRAMSHIFT_TRANSFER=remote\nVRAMSHIFT_HOST_MIB={host}"
            if row["Standalone"]:
                row["Arguments"] += " --sleep-idle-seconds 2"
        else:
            (root / "user").mkdir()
            row["Arguments"] += " " + subprocess.list2cmdline(
                [
                    "--output-directory",
                    str(root),
                    "--user-directory",
                    str(root / "user"),
                    "--temp-directory",
                    str(root / "temp"),
                ]
            )
        if args.backing_file and adapter == "llama":
            if row["Standalone"]:
                parser.error("File backing requires managed workers")
            row["Variables"] += "\nVRAMSHIFT_BACKING_FILE=" + str(args.backing_file.resolve(strict=True))
            row["Variables"] += "\nVRAMSHIFT_BACKING_FREE_MIB=1048576"
        if args.transfer:
            if row["Standalone"]:
                parser.error("Transfer options require managed workers")
            row["Variables"] = row.get("Variables", "") + "\nVRAMSHIFT_TRANSFER=" + args.transfer
        rows.append({k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in row.items()})

    def configure(*options):
        call = subprocess.run(
            [ctl, *options],
            env=env,
            check=True,
            capture_output=True,
            input=json.dumps(rows).encode(),
            timeout=60,
        )
        return json.loads(call.stdout)["result"]

    key.write_text(secrets.token_hex(24))
    try:
        preview = configure("preview", "-")
        changes = configure("apply", "-", "--preview", preview["preview"])["changes"]
        a, b = [r["id"] for r in changes]
        tool = "experiment/step_barriers.py" if args.barriers else "tools/check_stack.py"
        cmd = [
            sys.executable,
            "-B",
            ROOT / tool,
            "--ctl",
            ctl,
            "--llm",
            a,
            "--comfy",
            b,
            "--mode",
            args.mode,
            "--workflow",
            ROOT / "workflows/qwen.json",
            "--key-file",
            key,
            "--steps",
            *map(str, args.steps),
        ]
        if args.reference:
            cmd += ["--reference", args.reference]
        subprocess.run(cmd, env=env, check=True)
        run = subprocess.run(cmd + ["--run", "--report", root / "report.json"], env=env)
        sys.exit(run.returncode)
    finally:
        key.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
