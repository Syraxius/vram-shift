"""Fetch and verify a VRAMShift Unified Memory release or development kit. Never execute it."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

if __package__:
    from .alpha_check import package
else:
    from alpha_check import package

REPO = "Syraxius/vramshift-unified-memory"
BRANCH = "release/alpha-1"
WORKFLOW = ".github/workflows/check.yml"
NAMES = {"windows": "vramshift-windows-x64.zip", "linux": "vramshift-linux-x64.tar.gz"}
INSTALLERS = {"windows": "VRAMShift-Setup-x64.exe", "linux": "vramshift-linux-amd64.deb"}


def gh(*args):
    return subprocess.check_output(["gh", *args], stdin=subprocess.DEVNULL,
                                   env=dict(os.environ, GH_HOST="github.com", GH_PROMPT_DISABLED="1"), timeout=180)


def check_revision(revision):
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("Supply the full trusted commit SHA")


def trusted_run(revision, *, main=False):
    branch = "main" if main else BRANCH
    check_revision(revision)
    rows = json.loads(gh("run", "list", "-R", REPO, "-w", "check.yml", "-b", branch, "-e", "push",
                         "-s", "success", "--commit", revision, "--json", "databaseId,headSha"))
    if not rows or rows[0]["headSha"] != revision:
        raise ValueError("No successful push build for this revision. Check access and workflow status.")
    number = int(rows[0]["databaseId"])
    run = json.loads(gh("api", f"repos/{REPO}/actions/runs/{number}"))
    if (run["head_repository"]["full_name"] != REPO or run["head_branch"] != branch or
            run["head_sha"] != revision or run["event"] != "push" or run["path"] != WORKFLOW or
            run["conclusion"] != "success" or run["id"] != number):
        raise ValueError("Unexpected workflow provenance")
    return number


def check_release(tag, revision):
    check_revision(revision)
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?", tag):
        raise ValueError("Use an explicit VRAMShift version tag")
    release = json.loads(gh("api", f"repos/{REPO}/releases/tags/{tag}"))
    if release["tag_name"] != tag or release["draft"] is not False:
        raise ValueError("Expected a published release with the requested tag")
    obj = json.loads(gh("api", f"repos/{REPO}/git/ref/tags/{tag}"))["object"]
    if obj["type"] == "tag":
        obj = json.loads(gh("api", f"repos/{REPO}/git/tags/{obj['sha']}"))["object"]
    if obj["type"] != "commit" or obj["sha"] != revision:
        raise ValueError("Release tag and trusted checkout differ")


def verify_provenance(archive, revision, unattested_private=False, *, main=False):
    branch = "main" if main else BRANCH
    if main and unattested_private:
        raise ValueError("Main builds require GitHub attestation")
    if unattested_private:
        # Check current visibility, even for a build made before the repository became public.
        repo = json.loads(gh("api", f"repos/{REPO}"))
        if (repo.get("full_name") != REPO or repo.get("private") is not True or
                repo.get("visibility") != "private"):
            raise ValueError("The private preview exception requires a confirmed private upstream")
        return False
    try:
        gh("attestation", "verify", str(archive), "--repo", REPO,
           "--signer-workflow", f"{REPO}/{WORKFLOW}", "--source-ref", f"refs/heads/{branch}",
           "--source-digest", revision, "--predicate-type", "https://slsa.dev/provenance/v1",
           "--deny-self-hosted-runners")
    except subprocess.SubprocessError as exc:
        raise ValueError("GitHub attestation verification failed. No kit was extracted.") from exc
    return True


def fetch(base, system, revision, *, run=None, release=None, unattested_private=False, main=False):
    archive = base / NAMES[system]
    if release is not None:
        if unattested_private or main or run is not None:
            raise ValueError("Release downloads always require an attestation")
        check_release(release, revision)
        gh("release", "download", release, "-R", REPO, "-p", archive.name,
           "-p", archive.name + ".sha256", "-D", str(base))
    else:
        if run is None:
            raise ValueError("Missing trusted run")
        gh("run", "download", str(run), "-R", REPO, "-n", system+"-development", "-D", str(base))
    attested = verify_provenance(archive, revision, unattested_private, main=main)
    info = {}
    digest = package(archive, revision, info)
    return archive, info, dict(revision=revision, run=run, release=release, platform=system,
                               sha256=digest, manifest_sha256=info["manifest_sha256"],
                               github_attestation_verified=attested,
                               authenticode_verified=False if system == "windows" else None)


def prepare_installer(base, target, revision, system, number, release, main):
    name = INSTALLERS[system]
    if release:
        check_release(release, revision)
        gh("release", "download", release, "-R", REPO, "-p", name, "-p", name+".sha256", "-D", str(base))
    else:
        gh("run", "download", str(number), "-R", REPO, "-n", system+"-installer", "-D", str(base))
    installer = base / name
    checksum = base / (name + ".sha256")
    if any(p.is_symlink() or not p.is_file() for p in (installer, checksum)):
        raise ValueError("Missing or invalid installer files")
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    if checksum.read_text(encoding="ascii").split() != [digest, name]:
        raise ValueError("Installer checksum mismatch")
    verify_provenance(installer, revision, main=main)
    output = base / "verified"
    output.mkdir()
    installer.rename(output / name)
    checksum.rename(output / checksum.name)
    if target.exists() or target.is_symlink():
        raise ValueError("Destination changed while downloading")
    output.rename(target)
    return dict(revision=revision, run=number, release=release, platform=system, installer=str(target / name),
                sha256=digest, github_attestation_verified=True, launched=False,
                authenticode_verified=False if system == "windows" else None)


def prepare(target, revision, system, *, unattested_private=False, release=None, main=False, installer=False):
    if installer and (unattested_private or not (main or release)):
        raise ValueError("Installers require an attested main build or a published release")
    if main and (unattested_private or release is not None):
        raise ValueError("Choose an attested main build or a release")
    if system not in NAMES or platform.machine().lower() not in ("x86_64", "amd64"):
        raise ValueError("Supported targets are x64 Windows and native Linux")
    if target.exists() or target.is_symlink() or not target.parent.is_dir():
        raise ValueError("Use a new kit directory under an existing user-owned folder")
    number = trusted_run(revision, main=main) if release is None else None
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        base = Path(temp).resolve()
        if installer:
            return prepare_installer(base, target, revision, system, number, release, main)
        archive, info, result = fetch(base, system, revision, run=number, release=release,
                                      unattested_private=unattested_private, main=main)
        # Write only the verified files. Never restore archive ownership, links or special modes.
        output = base / "portable"
        output.mkdir(mode=0o700)
        windows = system == "windows"
        with (zipfile.ZipFile(archive) if windows else tarfile.open(archive,"r:gz")) as src:
            for name in [*info["files"], "manifest.json", *(["Setup.exe"] if windows else [])]:
                item = output / name
                item.parent.mkdir(parents=True, exist_ok=True)
                reader = src.open(name) if windows else src.extractfile("vramshift-linux-x64/" + name)
                with reader, item.open("xb") as dst:
                    shutil.copyfileobj(reader, dst)
                if not windows and name in ("VRAMShift","vramshiftctl","check","install","build/" + info["policy"]):
                    item.chmod(0o700)
        if target.exists() or target.is_symlink():
            raise ValueError("Destination changed while downloading")
        output.rename(target)
    return dict(result, launched=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--installer", action="store_true", help="Save the verified native installer without launching it")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--main", action="store_true", help="Verify a development build from main")
    source.add_argument("--release", metavar="TAG", help="Download the published assets for this version")
    source.add_argument("--unattested-private", action="store_true",
                        help="Trust the private development run without an attestation. Refused on public repos.")
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.target.absolute(), args.revision, platform.system().lower(),
                                 unattested_private=args.unattested_private, release=args.release,
                                 main=args.main, installer=args.installer)))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile, tarfile.TarError) as error:
        print(json.dumps({"error":str(error) if type(error) is ValueError else type(error).__name__}))
        sys.exit(1)
