"""List potential disclosure risks in reachable Git objects without printing matched content."""
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "credential": rb"(?:gh[pousr]_[a-zA-Z0-9]{28,}|github_pat_[a-zA-Z0-9_]{32,}|sk-[A-Za-z0-9_-]{32,}|AKIA[0-9A-Z]{16})",
    "private key": rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    "URL credentials": rb"https?://[^\s:/]{1,100}:[^@/\s]{4,}@",
    "absolute user path": rb"(?i)(?:[a-z]:[\\/]+users[\\/]+|/(?:home|Users)/)[a-z0-9_.-]+[\\/]",
    "workspace path": rb"(?i)(?:workspace|dev[/\\]+repos)[/\\]+[a-z0-9][\w-]+",
    "embedded user profile": rb"(?i)(?:%userprofile%|[$]env:userprofile|[$]home|[~])[/\\]+(?:desktop|documents|downloads)[/\\]+[a-z0-9]",
    "private IPv4": rb"(?<![\d.])(?:192\.168|172\.(?:1[6-9]|2\d|3[01])|10\.\d{1,3})\.\d{1,3}\.\d{1,3}(?![\d.])",
}
SENSITIVE = re.compile(r"(?i)(?:^|/)(?:apps\.v1\.json|apps\.xml|gpu-check\.json|runtime\.json|\.env(?:\..*)?|.*\.(?:pem|key|dmp|log|safetensors|basalt|gguf|pfx|zip|exe|dll))$")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def audit(ref="HEAD"):
    objects = git("rev-list", "--objects", ref).splitlines()
    findings = []
    blobs = commits = 0
    # Object listings show each blob just once, even when a second name is sensitive.
    for filename in git("ls-tree", "-rz", "--name-only", ref).split(b"\0"):
        if SENSITIVE.search(filename.decode(errors="replace")):
            findings.append([git("rev-parse", ref).strip().decode(), "sensitive snapshot filename"])
    for line in objects:
        oid, _, path = line.partition(b" ")
        obj = oid.decode("ascii")
        name = path.decode(errors="replace")
        kind = git("cat-file", "-t", obj).strip()
        if kind == b"blob":
            blobs += 1
            if SENSITIVE.search(name):
                findings.append([obj, "sensitive filename"])
            if int(git("cat-file", "-s", obj)) > 8 << 20:
                findings.append([obj, "oversized object needs manual review"])
                continue
            data = git("cat-file", "blob", obj)
            if b"\0" in data:
                continue
        elif kind == b"commit":
            commits += 1
            data = git("cat-file", "commit", obj)
        else:
            continue
        for category, pattern in PATTERNS.items():
            if re.search(pattern, data):
                findings.append([obj, category])
    return dict(revision=git("rev-parse", ref).strip().decode(), commits=commits, blobs=blobs,
                findings=findings, limitations="Heuristic scan of text and object names. Inspect binary contents and identities separately.")


if __name__ == "__main__":
    result = audit()
    print(json.dumps(result, indent=2))
    sys.exit(1 if result["findings"] else 0)
