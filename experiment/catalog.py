"""Versioned, local-only app catalog. Preserve the original .NET XML for rollback."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
import uuid
import xml.etree.ElementTree as ET

LIMIT = 1048576
DEFAULTS = dict(Name="", File="", Folder="", Arguments="", Rank="2", Adapter="cuda", Variables="",
                Url="", CopyUrl="false", Standalone="false", BudgetMiB="0", AutoPin="false")
FIELDS = {"Id", *DEFAULTS}


def normalize(item):
    if not isinstance(item, dict) or set(item) - FIELDS or not all(isinstance(v, str) for v in item.values()):
        raise ValueError("Unknown app fields. Use the version that saved this catalog.")
    row = dict(DEFAULTS, **item)
    if not re.fullmatch("[a-z0-9_]{1,64}", row.get("Id", "")):
        raise ValueError("Invalid app ID")
    if not 1 <= len(row["Name"].strip()) <= 64 or any(
            "\0" in v or (k != "Variables" and ("\r" in v or "\n" in v)) for k, v in row.items()):
        raise ValueError("Enter a name of up to 64 characters and single-line arguments.")
    if row["Rank"] not in ("1", "2", "3") or row["Adapter"] not in ("cuda", "llama", "comfy", "basalt"):
        raise ValueError("Invalid priority or integration.")
    if any(row[f] not in ("true", "false") for f in ("Standalone", "AutoPin", "CopyUrl")):
        raise ValueError("Invalid toggle")
    try:
        budget = int(row["BudgetMiB"])
    except ValueError:
        budget = -1
    if not (row["BudgetMiB"] == "0" or 256 <= budget <= 20480):
        raise ValueError("Choose Auto (0) or a budget of 256 to 20480 MiB.")
    if row["Url"]:
        url = urlsplit(row["Url"])
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            raise ValueError("Use an HTTP or HTTPS URL without credentials.")
    if not row["File"] or not row["Folder"]:
        raise ValueError("Choose an executable and working folder.")
    return row


def checked(rows):
    if not isinstance(rows, list) or len(rows) > 256:
        raise ValueError("Catalog must contain up to 256 apps.")
    rows = [normalize(item) for item in rows]
    if len({r["Id"] for r in rows}) != len(rows):
        raise ValueError("Duplicate app IDs")
    return rows


def read(path):
    if not path.exists():
        return []
    if path.stat().st_size > LIMIT:
        raise ValueError("Catalog exceeds 1 MiB")
    data = json.loads(path.read_bytes())
    if data.get("schema") != 1:
        raise ValueError("Unsupported catalog version. Existing data left unchanged.")
    return checked(data["apps"])


def write(path, rows):
    payload = json.dumps(dict(schema=1, apps=checked(rows)), indent=2).encode() + b"\n"
    if len(payload) > LIMIT:
        raise ValueError("Catalog exceeds 1 MiB")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def exclusive(folder):
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (folder / "catalog.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def migrate(xml):
    path = xml.with_name("apps.v1.json")
    if xml.exists() and not path.exists():
        if xml.stat().st_size > LIMIT:
            raise ValueError("Legacy catalog exceeds 1 MiB")
        root = ET.parse(xml).getroot()
        if root.tag != "ArrayOfPreset" or any(n.tag != "Preset" for n in root):
            raise ValueError("Unrecognized legacy catalog")
        rows = [{e.tag: e.text or "" for e in n} for n in root]
        for item in rows:
            item.setdefault("AutoPin", "false")
        write(path, rows)
    return path


def revision(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def change(path, command, running):
    rows = read(path)
    if command.get("revision") != revision(rows):
        raise ValueError("Catalog changed. Refresh and try again.")
    target = command.get("id", "")
    if target and target not in {r["Id"] for r in rows}:
        raise ValueError("The selected app no longer exists")
    if target in running and command["op"] == "remove":
        raise ValueError("Stop this instance before removing it.")
    if command["op"] == "remove" and target:
        rows = [item for item in rows if item["Id"] != target]
    elif command["op"] == "save":
        item = normalize(dict(command["app"], Id=target or uuid.uuid4().hex))
        if not all(Path(item[k]).is_absolute() for k in ("File", "Folder")):
            raise ValueError("Use absolute paths for the executable and working folder.")
        if target:
            rows = [item if row["Id"] == target else row for row in rows]
        else:
            rows.append(item)
    else:
        raise ValueError("Invalid catalog action")
    write(path, rows)
