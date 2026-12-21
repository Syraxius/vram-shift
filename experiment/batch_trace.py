"""Diagnostic only. Observe the pinned ComfyUI sampler inside a disposable worker."""
import hashlib
import importlib.abc
import importlib.util
import json
from pathlib import Path
import re
import runpy
import sys


def probe_mode(value):
    if value in ("0", "1"):
        return int(value)
    if not re.fullmatch(r"(?:split|pressure:[1-9]\d{0,3}):(?:[1-9]|1\d|20)(?:,(?:[1-9]|1\d|20))*", value):
        raise ValueError("Expected 0, 1, split:STEPS or pressure:MiB:STEPS (Wan steps 1-20)")
    if value.startswith("pressure:") and int(value.split(":")[1]) > 1024:
        raise ValueError("Diagnostic pressure must be at most 1024 MiB")
    return value


def instrument(source):
    # Only the single-device sampler. Record the threshold ComfyUI actually
    # used before restricting any batch. Never increase the chosen batch.
    start = source.index("\ndef _calc_cond_batch(")
    end = source.index("\ndef _calc_cond_batch_multigpu(", start)
    body = source[start:end]
    for anchor, replacement in (
        ("    model.current_patcher.prepare_state(timestep, model_options)",
         "    _probe_step = _nvsb_next(x_in)\n    model.current_patcher.prepare_state(timestep, model_options)"),
        ("                if model.memory_required(input_shape, cond_shapes=cond_shapes) * 1.5 < free_memory:",
         "                _required = model.memory_required(input_shape, cond_shapes=cond_shapes) * 1.5\n"
         "                if i == 1:\n                    _threshold = _required\n"
         "                if _required < free_memory:"),
        ("\n            input_x = []\n",
         "\n            to_batch = _nvsb_sample(_probe_step, x_in, to_batch, free_memory, _threshold)\n"
         "            input_x = []\n"),
    ):
        if body.count(anchor) != 1:
            raise RuntimeError("Sampler changed")
        body = body.replace(anchor, replacement)
    return source[:start] + body + source[end:]


class Watch(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, out, mode):
        self.out = out
        self.always_split = mode == 1
        self.step = 0
        self.hold = None
        self.pressure_mib = 0
        self.steps = set()
        if isinstance(mode, str):
            action, steps = mode.rsplit(":", 1)
            self.steps = set(map(int, steps.split(",")))
            if action.startswith("pressure:"):
                self.pressure_mib = int(action.split(":")[1])

    def begin(self, x):
        self.step += 1
        if self.pressure_mib and self.step in self.steps:
            # Make a real allocation visible to the stock memory query. Release
            # it immediately after batch selection, before any model execution.
            import torch
            self.hold = torch.empty(self.pressure_mib << 20, dtype=torch.uint8, device=x.device)
        return self.step

    def sample(self, step, x, batch, free, threshold):
        import torch
        held = self.hold is not None
        self.hold = None
        split = self.always_split or (not self.pressure_mib and step in self.steps)
        chosen = batch[:1] if split else batch
        raw = x.detach().contiguous().view(torch.uint8).cpu().numpy()
        with self.out.open("a") as log:
            print(json.dumps(dict(step=step, natural=len(batch), chunks=len(chosen), free=free,
                                  threshold=threshold, held_mib=self.pressure_mib if held else 0,
                                  latent=hashlib.sha256(raw.tobytes()).hexdigest())), file=log)
        return chosen

    def find_spec(self, fullname, path, target=None):
        if fullname == "comfy.samplers":
            return importlib.util.spec_from_file_location(fullname, Path("comfy/samplers.py").resolve(), loader=self)

    def exec_module(self, module):
        source = instrument(Path(module.__file__).read_text(encoding="utf8"))
        module.__dict__["_nvsb_sample"] = self.sample
        module.__dict__["_nvsb_next"] = self.begin
        exec(compile(source, module.__file__, "exec"), module.__dict__)


if __name__ == "__main__":
    out = Path(sys.argv.pop(1))
    mode = probe_mode(sys.argv.pop(1))
    sys.path[0] = str(Path.cwd())
    sys.meta_path.insert(0, Watch(out, mode))
    runpy.run_path("main.py", run_name="__main__")
