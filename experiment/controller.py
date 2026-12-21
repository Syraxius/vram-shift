"""Restartable Windows scheduling controller. No worker handles cross this boundary."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys

if __package__:
    from .desktop import Policy
else:
    from desktop import Policy


class Controller(Policy):
    """Guardian-side journal. Reconstruct acknowledged state without resending any CUDA commands."""
    def __init__(self, stack, lean_path, distro=None):
        self.command = [sys.executable, "-B", "-u", str(Path(__file__).resolve()), str(lean_path), distro or "-"]
        self.retired = self.restarts = 0
        self.process = None
        self.journal = []
        stack.callback(self.close)
        self.start()

    def authorize(self, name, job, epoch):
        expected = self(f"next {job} {epoch}")
        if name == "status" and expected == "pause":
            return
        if name != expected:
            raise RuntimeError(f"Controller refused {name} for epoch {epoch}")

    def opened(self, job, epoch):
        cmd = f"opened {job} {epoch}"
        if self(cmd) != "ok":
            raise RuntimeError("Cannot acknowledge native gate")
        self.journal.append((cmd, "ok"))


def run(lean, distro, epoch):
    with ExitStack() as stack:
        policy = Policy(stack, lean, distro)
        if epoch:
            policy.retired = epoch
            policy.start()
        opened = None
        for line in sys.stdin:
            cmd = line.strip()
            fields = cmd.split()
            if fields[0] in ("next", "opened") and len(fields) == 3:
                phase = policy("phase " + " ".join(fields[1:]))
                key = tuple(fields[1:])
                if fields[0] == "opened":
                    if phase == "running" and opened != key:
                        opened = key
                        reply = "ok"
                    else:
                        reply = "denied"
                else:
                    reply = {"restoring": "restore", "running": "pause" if opened == key else "open",
                             "copying": "copy", "unmapping": "unmap"}.get(phase, "denied")
            elif fields == ["controller"]:
                reply = str(os.getpid())
            elif fields == ["policy"]:
                reply = str(policy.process.pid)
            else:
                reply = policy(cmd)
            print(reply, flush=True)


if __name__ == "__main__":
    run(sys.argv[1], None if sys.argv[2] == "-" else sys.argv[2], int(sys.argv[3]))
