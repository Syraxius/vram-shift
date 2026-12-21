"""Offline check of a trusted VRAMShift development archive before extraction."""
import argparse
import json
from pathlib import Path
import re

from alpha_check import package

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{40}", args.revision):
        parser.error("Supply the full source commit from the trusted workflow run")
    info = {}
    digest = package(args.archive, args.revision, info)
    print(json.dumps(dict(revision=args.revision, sha256=digest, files=len(info["files"]),
                          manifest_sha256=info["manifest_sha256"])))
