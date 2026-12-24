"""Offline, fail-closed evidence review. No GitHub or publishing operations."""
import argparse
import hashlib
import json
import stat
from pathlib import Path
import sys
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.evaluate import verify, verify_linux_pair, verify_linux_basalt
from tools.matrix_report import report
from experiment.matrix import GROUPS
from experiment.qualification import load_archive


def policy_filename(files, windows):
    # Earlier qualification bundles are immutable and use the original command name.
    suffix = ".exe" if windows else ""
    names = [name + suffix for name in ("vramshift-policy", "nvsb")
             if "build/" + name + suffix in files]
    if len(names) != 1:
        raise ValueError("Missing or ambiguous policy executable")
    return names[0]


def package(path, revision, details=None):
    checksum = Path(str(path) + ".sha256").read_text().split()
    if checksum != [hashlib.sha256(path.read_bytes()).hexdigest(), path.name]:
        raise ValueError("Archive checksum mismatch")
    windows = path.suffix == ".zip"
    with (zipfile.ZipFile(path) if windows else tarfile.open(path, "r:gz")) as archive:
        if windows:
            if any(e.is_dir() or stat.S_ISLNK(e.external_attr >> 16) for e in archive.infolist()):
                raise ValueError("Unexpected ZIP entry")
            names = [s for s in archive.namelist() if not s.endswith("/")]
            read = archive.read
        else:
            prefix = "vramshift-linux-x64/"
            for e in archive:
                if (not (e.isdir() or e.isfile()) or not (e.name + "/").startswith(prefix)
                        or ".." in e.name.split("/") or "\\" in e.name):
                    raise ValueError("Unexpected tar entry")
            names = [e.name.removeprefix(prefix) for e in archive if e.isfile()]
            def read(name):
                return archive.extractfile(prefix + name).read()
        if len({n.casefold() for n in names}) != len(names) or any(
                any(p in (".", "..", "") or p.endswith((" ", ".")) for p in n.split("/"))
                or "\\" in n or ":" in n for n in names):
            raise ValueError("Ambiguous archive member")
        manifest = json.loads(read("manifest.json"))
        if manifest["revision"] != revision or manifest["schema"] != 1:
            raise ValueError("Different source revision")
        files = manifest["files"]
        expected = {"manifest.json", *files}
        if windows:
            expected.add("Setup.exe")
        policy = policy_filename(files, windows)
        required = {"VRAMShift.exe", "build/nvsb-apps.dll"} if windows else {
            "VRAMShift", "build/activity.so"}
        required.update({"LICENSE", "NOTICE", "notices/runtime.md", "notices/desktop.json"})
        if manifest.get("controller") == "rust-v1":
            required.update({"vramshiftctl.exe", "experiment/basalt_host.py", "HardwareCheck.exe",
                             "StabilityCheck.exe"} if windows else
                            {"vramshiftctl", "build/libnvsb.so", "install", "check"})
            if any(n.startswith("python/") or (n.endswith(".py") and n != "experiment/basalt_host.py")
                   for n in names):
                raise ValueError("Unexpected interpreter or script in native package")
        elif "controller" in manifest:
            raise ValueError("Unknown controller")
        else:
            if not windows:
                required.add("experiment/linux_session.py")
            required.update({"experiment/catalog.py", "experiment/launcher.py", "experiment/agent.py",
                             "experiment/controller.py", "experiment/kit.py"})
        if set(names) != expected or not required <= set(files):
            raise ValueError("Incomplete or unexpected runtime contents")
        if any(Path(n).suffix in {".key", ".basalt", ".gguf", ".safetensors", ".log"} or
               Path(n).name in {"apps.xml", "apps.v1.json", "local_fixtures.py"} for n in names):
            raise ValueError("Local data in runtime")
        for name, digest in files.items():
            if hashlib.sha256(read(name)).hexdigest() != digest:
                raise ValueError("Damaged package file")
        for name in ("LICENSE", "NOTICE"):
            if read(name) != (ROOT / name).read_bytes():
                raise ValueError("Project notices differ from checkout")
        inventory = json.loads(read("notices/desktop.json"))
        if not inventory["dependencies"] or any(not dep["texts"] or any(
                hashlib.sha256(inventory["notices"][ref].encode()).hexdigest() != ref
                for ref in dep["texts"]) for dep in inventory["dependencies"]):
            raise ValueError("Missing dependency license text")
        if details is not None:
            details.update(manifest_sha256=hashlib.sha256(read("manifest.json")).hexdigest(),
                           files=files, policy=policy, controller=manifest.get("controller"))
    return checksum[0]


def windows_result(name, data, kit):
    if data.get("passed") is not True or data.get("manifest_sha256") != kit["manifest_sha256"]:
        raise ValueError("Wrong build or failed result")
    if name in ("basalt-qwen", "basalt-deepseek"):
        expected = "unbound" if name == "basalt-qwen" else "deepseek"
        reference = json.loads((ROOT / f"evidence/{name}-4090.json").read_bytes())
        if kit.get("controller") == "rust-v1":
            sizes = data["restored_mib"]
            if (data["controller"] != "rust-v1" or data["same_instances"] is not True
                    or data["restored_rows"] != ["model", "tensor"] or len(sizes) != 2
                    or not all(type(n) is int and n > 0 for n in sizes)
                    or not sum(sizes) << 20 <= data["bytes_verified"] < (sum(sizes)+2) << 20):
                raise ValueError("Missing packaged Basalt restores")
        elif data["status"]["blocks"] <= 0:
            raise ValueError("No tracked blocks")
        if (data["model"] != expected or data["first"] != data["second"] or data["first"] != reference["first"]
                or data["resident_gib_override"] != (24 if expected == "deepseek" else None)
                or data["grants"] != 4 or data["restores"] != 2 or data["bytes_verified"] <= 0
                or data["retries"] != 0
                or data["dll_sha256"] != kit["files"]["build/nvsb-apps.dll"]):
            raise ValueError("Incomplete Basalt round trip")
        return
    if kit.get("controller") == "rust-v1" and data.get("watch") != ["timeout", "completed"]:
        raise ValueError("Missing agent alarm or completion")
    workload, count, frames = ("wan", 20, 33) if name == "video" else ("qwen", 8, 1)
    reference = load_archive(ROOT / ("evidence/pageable-wan" if workload == "wan" else "evidence/windows/pageable-qwen"))
    solo, = (r for r in reference if r["mode"] == "solo")
    controls = json.loads((ROOT / "evidence/pageable-wan/controls.json").read_bytes())["solo"]
    if (data["workload"] != workload or data["context"] != 131072 or data["frames"] != frames or
            data["pixels_sha256"] != solo["pixels_sha256"] or data["cached"] < 50000 or
            any(data[k] != controls[k] for k in ("reply_digest", "token_digest", "generated_tokens")) or
            data["telemetry"]["restored"] <= 0 or data["telemetry"]["retries"] or
            any(data[k] is not True for k in ("catalog_idempotent", "busy_stop_refused", "same_instances",
                                              "independent_stop", "followup"))):
        raise ValueError("Incomplete tray result")
    events = data["events"]
    sequence = ["submitted", "execution_start", "step", "step", "request", "sent", "first_token", "response",
                *(["step"] * (count - 2)), "execution_success", "followup"]
    times = [e["ms"] for e in events]
    ids = {e["prompt_id"] for e in events if e["event"] in ("submitted","execution_start","step","execution_success")}
    if ([e["event"] for e in events] != sequence or times != sorted(times) or len(ids) != 1 or
            not all(ids) or [e["value"] for e in events if e["event"] == "step"] != list(range(1,count+1))):
        raise ValueError("Different job or missing interruption")


def check_matrix_inputs(matrix, kit, revision):
    plan = json.loads((matrix/"plan.json").read_bytes())
    if (plan.get("candidate") != dict(revision=revision, manifest_sha256=kit["manifest_sha256"])
            or plan["wan_reserve"] != 8.5 or plan["pins"] != 0 or plan["partial"] or not plan["save"]
            or any(plan["code"].get(Path(key).name) != digest for key,digest in kit["files"].items()
                   if key.startswith("experiment/") and key.endswith(".py"))):
        raise ValueError("Comparison plan differs from the candidate")
    policy = policy_filename(kit["files"], True)
    for workload, context in GROUPS:
        data = json.loads((matrix/f"{workload}-{context}/inputs.json").read_bytes())
        if (data.get("batch_probe") is not None or data["solo_hold_mib"] != 0 or
                any(data["sha256"].get(name) != kit["files"]["build/" + name] for name in (policy,"nvsb-apps.dll"))):
            raise ValueError("Instrumented trial or wrong native build")


def review(matrix, artifacts, revision):
    verify()
    result = {"candidate": "v0.1.0-alpha.5", "revision": revision, "artifacts": {}, "blocked": []}
    blocked = result["blocked"]
    if not revision or len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        blocked.append("Specify a full candidate commit")
    kits = {"linux": {}, "windows": {}}
    for platform, file in (("linux","vramshift-linux-x64.tar.gz"), ("windows","vramshift-windows-x64.zip")):
        try:
            result["artifacts"][file] = package(artifacts / file, revision, kits[platform])
        except (OSError, ValueError, KeyError, TypeError, tarfile.TarError, zipfile.BadZipFile) as e:
            blocked.append(file + " · " + type(e).__name__)
    if matrix is None:
        blocked.append("Windows comparison missing")
    else:
        try:
            stats = report(matrix)
            result["comparison"] = {k:v for k,v in stats.items() if k != "groups"}
            if stats["total"] != 320 or not stats["complete"] or not stats["timing_pass"]:
                blocked.append("Windows comparison incomplete or failed")
            check_matrix_inputs(matrix, kits["windows"], revision)
        except (OSError, KeyError, ValueError, TypeError, IndexError):
            blocked.append("Windows comparison inputs unverified")
    for platform, names in (("linux", ["pair-normal", "pair-reverse", "basalt"]),
                            ("windows", ["glimmer", "basalt-qwen", "basalt-deepseek", "image", "video"])):
        for name in names:
            file = artifacts / f"{platform}-{name}.json"
            try:
                data = json.loads(file.read_bytes())
                if (data["revision"] != revision or data["passed"] is not True or
                        data["manifest_sha256"] != kits[platform]["manifest_sha256"]):
                    raise ValueError("Invalid evidence")
                if (platform == "linux" and name.startswith("pair-") and kits[platform].get("controller") == "rust-v1"
                        and data.get("watch") != ["completed", "completed"]):
                    raise ValueError("Missing Linux job completions")
                if platform == "windows":
                    windows_result(name, data, kits[platform])
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                blocked.append(f"Missing passing candidate result for {platform} {name}")
    try:
        verify_linux_pair(*(json.loads((artifacts / f"linux-pair-{name}.json").read_bytes())
                            for name in ("normal", "reverse")))
    except (OSError, ValueError, KeyError, TypeError):
        blocked.append("Linux launch orders and outputs need verification")
    try:
        verify_linux_basalt(json.loads((artifacts / "linux-basalt.json").read_bytes()))
    except (OSError, ValueError, KeyError, TypeError):
        blocked.append("Basalt handoff needs verification")
    result["ready_for_manual_review"] = not blocked
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", type=Path)
    parser.add_argument("--artifacts", type=Path, default=ROOT / "build")
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    data = review(args.matrix, args.artifacts, args.revision)
    print(json.dumps(data, indent=2))
    sys.exit(0 if data["ready_for_manual_review"] else 1)
