"""Index locked desktop dependencies and copy their bundled notice texts for review."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"


def gather(target):
    seen = set()
    for manifest in (DESKTOP / "src-tauri/Cargo.toml", DESKTOP.parent / "runtime/Cargo.toml"):
        metadata = json.loads(subprocess.check_output(["cargo", "metadata", "--locked", "--manifest-path",
            manifest, "--format-version", "1", "--filter-platform", target]))
        for item in metadata["packages"]:
            if item["source"] is not None and item["id"] not in seen:
                seen.add(item["id"])
                yield "cargo", item, Path(item["manifest_path"]).parent
    lock = json.loads((DESKTOP/"package-lock.json").read_bytes())
    for rel, record in lock["packages"].items():
        if rel and not record.get("dev") and not record.get("optional"):
            folder = DESKTOP / rel
            yield "npm", json.loads((folder/"package.json").read_bytes()), folder


def generate(target, out):
    deps, texts = [], {}
    resources = Path(__file__).resolve().parent / "licenses"
    index = json.loads((resources/"index.json").read_bytes())
    for source, item, path in gather(target):
        refs = []
        for file in sorted(path.iterdir()):
            if not file.is_file() or not file.name.lower().startswith(("license", "notice", "copying", "copyright")):
                continue
            content = file.read_text(encoding="utf8", errors="replace").strip()
            digest = hashlib.sha256(content.encode()).hexdigest()
            refs.append(digest)
            texts[digest] = content
        dep = dict(manager=source, name=item["name"], version=item["version"],
                   declared=item.get("license"), texts=refs)
        if not refs:
            key = item["name"] + "-" + item["version"]
            if source != "cargo" or key not in index:
                raise ValueError("Review missing dependency notice for " + key)
            supplied = index[key]
            raw = (resources / supplied["file"]).read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != supplied["sha256"]:
                raise ValueError("Unexpected license digest for " + key)
            refs.append(digest)
            texts[digest] = raw.decode()
            dep.update(source_archive=supplied["source"], notice_url=supplied["notice_url"])
        if source == "cargo":
            dep.setdefault("source_archive",
                           f'https://crates.io/api/v1/crates/{item["name"]}/{item["version"]}/download')
        deps.append(dep)
    out.parent.mkdir(exist_ok=True, parents=True)
    out.write_text(json.dumps(dict(target=target, dependencies=deps, notices=texts),
                              indent=2, sort_keys=True) + "\n", encoding="utf8")
    print(f"{len(deps)} dependencies, {len(texts)} distinct texts, "
          f"{sum(not d['texts'] for d in deps)} packages without a top-level notice")


if __name__ == "__main__":
    generate(sys.argv[1], Path(sys.argv[2]))
