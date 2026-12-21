"""Stage both verified assets for review. Only --draft writes to GitHub. Never publish."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

if __package__:
    from . import prepare_kit as kit
else:
    import prepare_kit as kit

TAG = "v0.1.0-alpha.1"
ROOT = Path(__file__).resolve().parents[1]


def release_notes(revision, number, builds):
    base = f"https://github.com/{kit.REPO}"
    tree = f"{base}/blob/{revision}"
    notes = [
        "Let a local LLM plan, supervise and review a ComfyUI render on one NVIDIA GPU. "
        "Both apps keep their own APIs. The agent host can use `vramshiftctl watch` to receive "
        "a completion, failure or deadline event for one prompt.",
        "",
        f"[See the local agent run]({tree}/docs/local-agent.md#one-job-two-wake-ups) · "
        f"[Check your setup]({tree}/docs/choosing.md) · [JSON CLI]({tree}/docs/cli.md)",
        "",
        "This experimental preview requires fresh app launches, sufficient host RAM and a "
        "supported workload. Windows can interrupt selected renders. Linux waits for idle. "
        "Wan pixels can vary with free VRAM. A driver or supervisor failure can lose work.",
        "",
        f"[Setup and verification]({tree}/docs/agents.md#check-a-package) · "
        f"[Compatibility]({tree}/compatibility.json) · [Hardware evidence]({tree}/docs/qualification.md) · "
        f"[Rollback]({tree}/docs/release.md)",
        "",
        f"Source [`{revision}`]({base}/tree/{revision}) · [Build {number}]({base}/actions/runs/{number})",
        "",
        "| Archive | SHA-256 |", "| --- | --- |",
        *[f"| {name} | `{data['sha256']}` |" for name, data in builds.items()],
        "",
    ]
    if all(build["github_attestation_verified"] for build in builds.values()):
        notes.append("Both archives have verified GitHub build attestations. "
                     "The Windows executables have no Authenticode signature.")
    else:
        notes.append("PRIVATE REHEARSAL ONLY. These binaries have no attestation.")
    return "\n".join(notes) + "\n"


def create_draft(directory, revision, builds):
    if set(builds) != set(kit.NAMES.values()) or not all(
            b["github_attestation_verified"] is True and b["revision"] == revision for b in builds.values()):
        raise ValueError("Both platform attestations must match the release commit")
    repo = json.loads(kit.gh("api", f"repos/{kit.REPO}"))
    if repo["full_name"] != kit.REPO or repo["visibility"] != "public":
        raise ValueError("Draft creation requires the public upstream")
    if json.loads(kit.gh("api", f"repos/{kit.REPO}/git/matching-refs/tags/{TAG}")):
        raise ValueError("Tag already exists. Inspect existing releases before proceeding.")
    assets = [directory / (name + suffix) for name in builds for suffix in ("", ".sha256")]
    expected = {f.name: "sha256:" + hashlib.sha256(f.read_bytes()).hexdigest() for f in assets}
    if any(expected[n] != "sha256:" + data["sha256"] for n,data in builds.items()):
        raise ValueError("Staged bytes changed")
    kit.gh("release", "create", TAG, "-R", kit.REPO, "--target", revision, "--draft",
           "--prerelease", "--latest=false", "--title", f"VRAMShift {TAG}", "--notes-file",
           str(directory / "notes.md"), *map(str, assets))
    draft = json.loads(kit.gh("release", "view", TAG, "-R", kit.REPO, "--json",
                             "isDraft,isPrerelease,targetCommitish,assets,url"))
    if (draft["isDraft"] is not True or draft["isPrerelease"] is not True or
            draft["targetCommitish"] != revision or
            {a["name"]:a["digest"] for a in draft["assets"]} != expected):
        raise ValueError("Check the draft on GitHub. Remote release metadata or asset digests differ.")
    return draft["url"]


def stage(target, revision, *, unattested_private=False, draft=False):
    if draft and unattested_private:
        raise ValueError("A private rehearsal cannot upload anything")
    if target.exists() or target.is_symlink() or not target.parent.is_dir():
        raise ValueError("Choose a new staging folder under an existing directory")
    number = kit.trusted_run(revision)
    builds = {}
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        output = Path(temp) / "release"
        output.mkdir(mode=0o700)
        for system in kit.NAMES:
            base = Path(temp) / system
            base.mkdir()
            archive, info, result = kit.fetch(base, system, revision, run=number,
                                               unattested_private=unattested_private)
            for name in (archive.name, archive.name + ".sha256"):
                (base/name).rename(output/name)
            builds[archive.name] = result
        (output/"notes.md").write_text(release_notes(revision, number, builds), encoding="utf-8")
        (output/"review.json").write_text(json.dumps(builds, indent=2) + "\n", encoding="utf-8")
        output.rename(target)
    url = create_draft(target, revision, builds) if draft else None
    return dict(tag=TAG, run=number, revision=revision, folder=str(target), draft=url, published=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--revision", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--unattested-private", action="store_true", help="Local rehearsal only")
    mode.add_argument("--draft", action="store_true", help="Upload a draft prerelease for manual review")
    args = parser.parse_args()
    try:
        print(json.dumps(stage(args.folder.absolute(), args.revision,
                               unattested_private=args.unattested_private, draft=args.draft)))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Staging failed. {error}\n")
