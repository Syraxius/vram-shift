"""Run the local RTX40 server with one model. Only its --serve engine gets the CUDA tools."""
import json
import os
from pathlib import Path
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def forward_engine(lifeline, handles, tool, target):
    spawn = lifeline.popen
    used = False

    def launch(args, **kwargs):
        nonlocal used
        if len(args) < 2 or args[1] != "--serve":
            return spawn(args, **kwargs)
        require(not used and Path(args[0]).resolve() == target, "Unexpected Basalt engine launch")
        used = True
        options = subprocess.STARTUPINFO()
        options.lpAttributeList = {"handle_list": handles}
        env = dict(kwargs.pop("env", None) or os.environ, CUDA_INJECTION64_PATH=tool,
                   NVSB_READ=str(handles[0]), NVSB_WRITE=str(handles[1]), NVSB_APP_TARGET=str(target))
        try:
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            return spawn(args, env=env, startupinfo=options, close_fds=True, **kwargs)
        finally:
            import _winapi
            for handle in handles:
                _winapi.CloseHandle(handle)
    lifeline.popen = launch


def serve(alias, loopback=False, resident_gib=None, lab_elastic=False):
    handles = [int(os.environ.pop(name)) for name in ("NVSB_READ", "NVSB_WRITE")]
    for handle in handles:
        os.set_handle_inheritable(handle, False)
    tool = os.environ.pop("NVSB_TOOL")
    target = Path(os.environ.pop("NVSB_APP_TARGET")).resolve()
    ENGINE = Path.cwd().resolve()
    TF = ENGINE.parent.parent
    require(target == (ENGINE / "bin/basalt.exe").resolve(), "Unexpected engine path")
    sys.path[:0] = [str(TF / "tools"), str(ENGINE)]
    import local_basalt as local
    require(not local.CLIENT and not local.running(), "Basalt already open or configured as a LAN client")
    if loopback:
        local.SETTINGS = dict(local.SETTINGS, server=dict(local.SETTINGS["server"], host="127.0.0.1"))
        local.LIVE = Path(os.environ["TEMP"]) / "nvsb-basalt-{}.json".format(os.getpid())
    local.require_key()
    rows = [entry for entry in local.local_entries() if entry["alias"] == alias]
    require(len(rows) == 1, "Missing local Basalt pack")
    if lab_elastic:
        require(loopback, "Elastic cache experiment requires an isolated server")
        rows[0] = dict(rows[0], **{"vram-elastic": True})
    if resident_gib is not None:
        require(loopback and 1 <= resident_gib <= rows[0].get("resident-budget-gib", 0),
                "Only a smaller test cache is supported")
        rows[0] = dict(rows[0], **{"resident-budget-gib": resident_gib})
    os.environ.update(BASALT_MODELS_JSON=json.dumps(rows), USERPROFILE=str(TF), HOME=str(TF))
    from serve.engine import lifeline
    forward_engine(lifeline, handles, tool, target)
    local.serve()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--loopback", action="store_true")
    parser.add_argument("--lab-elastic", action="store_true")
    parser.add_argument("--resident-gib", type=int)
    args = parser.parse_args()
    require(args.port == 8090, "Expected the local Basalt server port")
    serve(args.model, args.loopback, args.resident_gib, args.lab_elastic)
