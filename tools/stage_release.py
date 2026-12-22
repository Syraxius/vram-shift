"""Stage verified packages for review. Only --draft writes to GitHub. Never publish."""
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

TAG = "v0.1.0-alpha.3"
ROOT = Path(__file__).resolve().parents[1]
ASSETS = set(kit.NAMES.values()) | set(kit.INSTALLERS.values())


def release_notes(revision, number, builds):
    base = f"https://github.com/{kit.REPO}"
    tree = f"{base}/blob/{revision}"
    notes = [
        "## Keep your AI apps running through a scheduler restart",
        "",
        "Each managed app now has its own guardian. If the scheduler exits, VRAMShift reconnects "
        "a replacement while your apps keep their processes and GPU assignments.",
        "",
        f"On an RTX 4090, [three CUDA workers survived two scheduler terminations]({tree}/evidence/windows-scheduler-recovery-4090.json). "
        "All six readbacks matched the original data.",
        "",
        "- Open **Activity** or run `vramshiftctl status` to see recovery events.",
        "- Eligible memory copies get one verified retry. An uncertain restore keeps the affected work paused or stops the affected worker.",
        "- `watch` can report `unconfirmed` if a job loses its original instance. VRAMShift never resubmits prompts.",
        f"- Use [`vramshiftctl resume`]({tree}/docs/recovery.md#resume-an-app-checkpoint) with a trusted file saved by a checkpoint-aware app.",
        "",
        f"[Recovery guide]({tree}/docs/recovery.md) · [Install or upgrade]({tree}/docs/install.md) · "
        f"[Changes since alpha.2]({base}/compare/v0.1.0-alpha.2...{TAG})",
        "",
        f"[See the local agent run]({tree}/docs/local-agent.md#one-job-two-wake-ups) · "
        f"[Check your setup]({tree}/docs/choosing.md) · [JSON CLI]({tree}/docs/cli.md)",
        "",
        "Finish active jobs and close the tray before upgrading. This experimental preview requires fresh app launches, sufficient host RAM and a "
        "supported workload. Windows can interrupt selected renders. On Linux, enable interruption on the ComfyUI row for tested llama.cpp pairs. "
        "Wan pixels can vary with free VRAM. A driver or supervisor failure can lose work.",
        "",
        f"[Setup and verification]({tree}/docs/agents.md#check-a-package) · "
        f"[Compatibility]({tree}/compatibility.json) · [Hardware evidence]({tree}/docs/qualification.md) · "
        f"[Rollback]({tree}/docs/release.md)",
        "",
        f"Source [`{revision}`]({base}/tree/{revision}) · [Build {number}]({base}/actions/runs/{number})",
        "",
        "| Download | SHA-256 |", "| --- | --- |",
        *[f"| {name} | `{data['sha256']}` |" for name, data in builds.items()],
        "",
    ]
    if all(build["github_attestation_verified"] for build in builds.values()):
        notes.insert(0, f"[Download for Windows x64]({base}/releases/download/{TAG}/{kit.INSTALLERS['windows']}) · "
                        f"[Download for Debian / Ubuntu x64]({base}/releases/download/{TAG}/{kit.INSTALLERS['linux']})\n")
        notes.append("All packages have verified GitHub build attestations. "
                     "The Windows executables have no Authenticode signature.")
    else:
        notes.append("PRIVATE REHEARSAL ONLY. These binaries have no attestation.")
    return "\n".join(notes) + "\n"


def create_draft(directory, revision, builds):
    if set(builds) != ASSETS or not all(
            b["github_attestation_verified"] is True and b["revision"] == revision for b in builds.values()):
        raise ValueError("Both installers and portable packages must match the attested release commit")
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
           "--prerelease", "--latest=false", "--title", f"VRAMShift Unified Memory {TAG}", "--notes-file",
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
            if not unattested_private:
                downloads = base / "downloads"
                downloads.mkdir()
                ready = base / "installer"
                result = kit.prepare_installer(downloads, ready, revision, system, number, None, False)
                result.pop("installer")
                name = kit.INSTALLERS[system]
                for suffix in ("", ".sha256"):
                    (ready / (name + suffix)).rename(output / (name + suffix))
                builds[name] = result
        if not unattested_private:
            # Preview only. The publicly hosted download links live in the release notes.
            (output/"index.html").write_bytes((ROOT/"packaging/downloads.html").read_bytes())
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
