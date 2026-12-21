"""Manage VRAMShift apps and processes without opening the desktop. Run status first."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import uuid

if __package__:
    from . import catalog, recipes
else:
    import catalog
    import recipes


def dispatch(**request):
    import launcher
    try:
        return launcher.dispatch(request)
    except RuntimeError as exc:
        # Controllers can include private paths or arguments. Only map known refusals.
        if request["op"] == "stop" and "app is busy." in str(exc).lower():
            raise ValueError("App is busy. Leave it running until its work finishes.") from None
        raise


def instance_id(instance):
    # A later agent can target the observed lifetime without printing the controller token.
    if instance and instance.get("token"):
        return hashlib.sha256(instance["token"].encode()).hexdigest()
    return None


def summary(row):
    app, live = row["app"], row["instance"]
    return dict(id=app["Id"], name=app["Name"], adapter=app["Adapter"], rank=int(app["Rank"]),
                shared=app["Standalone"] == "false", budget_mib=int(app["BudgetMiB"]),
                auto_pin=app["AutoPin"] == "true", port=row["port"], status=row["status"],
                pid=(live or {}).get("pid"), owner=row["owner"], instance_id=instance_id(live),
                tracked_mib=(live or {}).get("tracked"), parked_mib=(live or {}).get("snapshot"))


def select(board, row_id):
    for row in board["rows"]:
        if row["app"]["Id"] == row_id:
            return row
    raise ValueError("Unknown app ID. Refresh status.")


def status():
    board = dispatch(op="list")
    return dict(platform=board["platform"], device=board["device"], revision=board["revision"],
                rows=[summary(row) for row in board["rows"]],
                transfers=[{k: e[k] for k in ("row", "action", "kind", "ms", "mib") if k in e}
                           for e in board["events"]])


def validate(app):
    if not isinstance(app, dict) or not app or "Id" in app:
        raise ValueError("Supply app fields as a JSON object without Id.")
    row = catalog.normalize(dict(app, Id="pending"))
    exe, folder = Path(row["File"]), Path(row["Folder"])
    if not (exe.is_absolute() and exe.is_file() and folder.is_absolute() and folder.is_dir()
            and (exe.suffix.lower() == ".exe" if os.name == "nt" else os.access(exe, os.X_OK))):
        raise ValueError("Choose a local executable and working folder with absolute paths.")
    args = row["Arguments"]
    port = recipes.port_of(row)
    if row["Standalone"] == "false":
        if row["Adapter"] == "cuda" and os.name != "nt":
            raise ValueError("Linux sharing needs a supported server integration.")
        if row["Adapter"] != "cuda" and (not port or len(re.findall(r"(?:^|\s)--port(?=[=\s])", args)) != 1):
            raise ValueError("Use a single explicit --port for a shared server.")
        if os.name == "nt" and row["Adapter"] == "basalt" and port != 8090:
            raise ValueError("The Windows Basalt bridge requires its configured port 8090.")
    if re.search(r"(?i)--(?:api[-_]key|token|password)(?:=|\s)", args):
        raise ValueError("Keep secrets out of arguments. Use a supported @file: variable.")
    for line in row["Variables"].splitlines():
        key, sep, value = line.partition("=")
        if line.strip() and (not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key)
                             or key.upper().startswith(("NVSB_", "CUDA_INJECTION", "LD_PRELOAD"))
                             or (re.search("KEY|TOKEN|SECRET|PASSWORD", key, re.I)
                                 and not value.startswith("@file:"))):
            raise ValueError("Unsupported environment setting. Use @file: for credentials.")
    return row


def configure(document, approval=None, *, revision=None):
    if (not isinstance(document, list) or not document or len(document) > 256
            or not all(isinstance(app, dict) for app in document)):
        raise ValueError("Supply a nonempty JSON array of app definitions.")
    candidates = [validate(app) for app in document]
    xml = recipes.config_path()
    with catalog.exclusive(xml.parent):
        path = xml.with_name("apps.v1.json")
        if xml.exists() and not path.exists():
            raise ValueError("Run status once to migrate the old XML catalog, then retry.")
        rows = catalog.read(path)
        current = catalog.revision(rows)
        if revision is not None and current != revision:
            raise ValueError("Catalog changed. Refresh status.")
        applying = approval is not None or revision is not None
        ticket = hashlib.sha256((current + catalog.revision(candidates)).encode()).hexdigest()
        if approval is not None and ticket != approval:
            raise ValueError("Catalog or input changed. Preview again.")
        changes = []
        for candidate in candidates:
            name = candidate["Name"].strip().casefold()
            matches = [r for r in rows if r["Name"].strip().casefold() == name]
            if matches:
                if len(matches) != 1 or dict(matches[0], Id="pending") != candidate:
                    raise ValueError("Name already in use with different settings. Use update or choose another name.")
                row, action = matches[0], "keep"
            else:
                row, action = dict(candidate, Id=uuid.uuid4().hex), "add"
                rows.append(row)
            port = recipes.port_of(row)
            same = [r["Name"] for r in rows if r is not row and port and recipes.port_of(r) == port]
            changes.append(dict(name=row["Name"], action=action, adapter=row["Adapter"], port=port,
                                shared=row["Standalone"] == "false", same_port=same,
                                id=row["Id"] if applying or action == "keep" else None))
        catalog.checked(rows)
        if applying and any(c["action"] == "add" for c in changes):
            catalog.write(path, rows)
        return dict(changes=changes, applied=applying, preview=ticket,
                    revision=catalog.revision(rows) if applying else current)


def update(row_id, fields, revision):
    if not isinstance(fields, dict) or not fields or "Id" in fields:
        raise ValueError("Supply a nonempty JSON patch without Id.")
    board = dispatch(op="list")
    if revision != board["revision"]:
        raise ValueError("Catalog changed. Refresh status.")
    row = select(board, row_id)
    app = dict(row["app"])
    del app["Id"]
    app = validate({**app, **fields})
    app["Id"] = row_id
    if any(r["app"]["Id"] != row_id and r["app"]["Name"].strip().casefold() == app["Name"].strip().casefold()
           for r in board["rows"]):
        raise ValueError("Another app already has that name.")
    # The desktop rechecks this revision under its catalog lock before writing.
    dispatch(op="save", id=row_id, app=app, revision=revision)
    return dict(id=row_id, updated=sorted(fields), next_launch=True)


def read_input(path):
    if str(path) == "-":
        data = sys.stdin.buffer.read(catalog.LIMIT + 1)
    else:
        with path.open("rb") as stream:
            data = stream.read(catalog.LIMIT + 1)
    if len(data) > catalog.LIMIT:
        raise ValueError("Input exceeds 1 MiB.")
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("Invalid UTF-8 JSON input.") from None


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse otherwise prints untrusted input verbatim to stderr.
        raise ValueError("Invalid command or options. See " + self.prog + " --help.")


def main(argv=None):
    parser = Parser(prog="vramshiftctl", description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("status", help="List apps, priorities, instance IDs, memory and transfers")
    commands.add_parser("check-gpu", help="Test an idle GPU with two small CUDA workers")
    get = commands.add_parser("get", help="Inspect one app and its current process", allow_abbrev=False)
    get.add_argument("id")
    get.add_argument("--output", type=Path, help="Write complete private settings to a new local JSON file")
    for name, help_text in (("add", "Create or reuse an identical app"),
                            ("update", "Patch selected fields for the next launch"),
                            ("remove", "Delete a stopped app from the list"),
                            ("start", "Start one saved app")):
        sub = commands.add_parser(name, help=help_text, allow_abbrev=False)
        if name != "add":
            sub.add_argument("id")
        if name in ("add", "update"):
            sub.add_argument("file", type=Path, help="JSON object or - for stdin")
        sub.add_argument("--revision", required=True, help="Catalog revision from status or get")
    for name in ("preview", "apply"):
        sub = commands.add_parser(name, help=name.capitalize() + " a batch of additions", allow_abbrev=False)
        sub.add_argument("file", type=Path, help="JSON array or - for stdin")
        if name == "apply":
            sub.add_argument("--preview", required=True)
    stop = commands.add_parser("stop", help="Stop only the observed instance", allow_abbrev=False)
    stop.add_argument("id")
    guard = stop.add_mutually_exclusive_group(required=True)
    guard.add_argument("--instance", help="instance_id from status, get or start")
    guard.add_argument("--token", help="Original private token from start")
    args = parser.parse_args(argv)
    if args.cmd == "status":
        return status()
    if args.cmd == "get":
        board = dispatch(op="list")
        row = select(board, args.id)
        if args.output:
            # Never overwrite or follow a symlink, and never expand @file: references.
            with os.fdopen(os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
                out.write(json.dumps({k: v for k, v in row["app"].items() if k != "Id"}, indent=2).encode())
        return dict(revision=board["revision"], row=summary(row))
    if args.cmd == "check-gpu":
        return dispatch(op="check_gpu")
    if args.cmd == "add":
        return configure([read_input(args.file)], revision=args.revision)
    if args.cmd == "update":
        return update(args.id, read_input(args.file), args.revision)
    if args.cmd == "remove":
        dispatch(op="remove", id=args.id, revision=args.revision)
        return dict(id=args.id, removed=True)
    if args.cmd in ("preview", "apply"):
        return configure(read_input(args.file), getattr(args, "preview", None))
    if args.cmd == "start":
        dispatch(op="start", id=args.id, revision=args.revision)
        row = select(dispatch(op="list"), args.id)
        if not row["instance"]:
            raise RuntimeError("Launch could not be confirmed. Check status.")
        return dict(id=args.id, pid=row["instance"]["pid"], token=row["instance"]["token"],
                    instance_id=instance_id(row["instance"]))
    if args.instance is not None:
        live = select(dispatch(op="list"), args.id)["instance"]
        if not live or instance_id(live) != args.instance:
            raise ValueError("Instance changed or stopped. Refresh status.")
        args.token = live["token"]
    return dispatch(op="stop", id=args.id, token=args.token)


if __name__ == "__main__":
    try:
        print(json.dumps({"result": main()}))
    except Exception as exc:
        # Never echo raw controller errors or a failing command line into an agent transcript.
        print(json.dumps({"error": str(exc)[:256] if type(exc) is ValueError else type(exc).__name__}))
        sys.exit(1)
