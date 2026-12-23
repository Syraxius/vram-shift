"""Isolated eager-mode experiment for repeated, frozen linear projections."""
from contextlib import ExitStack, nullcontext
from copy import copy
from functools import partial
import logging
import weakref


def same_storage_value(torch, x, key):
    return (x.shape == key.shape and x.dtype == key.dtype and x.device == key.device
            and torch.equal(x.view(torch.uint8), key.view(torch.uint8)))


def victims(retained, required, value):
    """Rank by transfer bytes avoided per cached byte when results compete.

    Replace a subset only for a strict increase in total avoided weight bytes.
    Sizes are a proxy. Actual transfers also depend on cache residency.
    """
    if required <= 0:
        return []
    freed = displaced = 0
    selected = []
    for layer, (size, cost) in sorted(retained.items(), key=lambda row: row[1][1] / row[1][0]):
        displaced += cost
        if displaced >= value:
            return None
        freed += size
        selected.append(layer)
        if freed >= required:
            return selected
    return None


class Discovery:
    """Select a tensor broadcast across separate weight groups by identity."""
    def __init__(self):
        self.first = {}
        self.selected = None

    def shared(self, owner, x):
        if self.selected is not None:
            return self.selected is x
        found = self.first.get(id(x))
        if found is None or found[0]() is not x:
            self.first[id(x)] = (weakref.ref(x), owner)
        elif found[1] != owner:
            self.selected = x
            return True
        return False


class ProjectionMemo:
    """One immutable input snapshot and bounded results for a frozen patch."""
    def __init__(self, torch, versioned, budget=512 << 20, transient=False):
        self.torch, self.versioned, self.budget = torch, versioned, budget
        self.transient = transient
        self.entries = {}
        self.retained = {}
        self.key = None
        self.used = 0

    def project_once(self, layer, x, original):
        """Use the framework's ordinary temporary cast for disposable weights.

        Operate on a shallow module copy. Never remap, evict, or change a live
        VBAR allocation. A subsequent miss still has the original CPU source.
        """
        torch = self.torch
        if (not self.transient or x.ndim < 2 or not getattr(layer, "comfy_cast_weights", False)
                or "_v" not in vars(layer) or hasattr(layer, "_prefetch")
                or getattr(layer, "_v_signature", None) is not None
                or not self.plain(layer) or layer.weight is None):
            return original(x)
        params = [p for p in (layer.weight, layer.bias) if p is not None]
        if any(type(p) not in (torch.Tensor, torch.nn.Parameter) or p.device.type != "cpu"
               or p.dtype != x.dtype or not p.is_contiguous() for p in params):
            return original(x)
        output_size = (x.numel() // x.shape[-1]) * layer.weight.shape[0] * x.element_size()
        weight_size = sum(p.numel() * p.element_size() for p in params)
        if (output_size >= weight_size or output_size + self.used > self.budget
                or weight_size > 128 << 20):
            return original(x)
        temp = copy(layer)
        del temp._v
        del temp.forward
        self.transient_bytes += weight_size
        return temp.forward(x)

    @staticmethod
    def version(tensor):
        return None if tensor is None or tensor.is_inference() else tensor._version

    def reusable(self, device):
        if self.key is None or device != self.key.device or not self.entries:
            return False
        for layer, (weight, bias, w_version, b_version, _) in self.entries.items():
            if (not self.plain(layer) or layer.weight is not weight or layer.bias is not bias
                    or w_version != self.version(weight) or b_version != self.version(bias)):
                return False
        return True

    @staticmethod
    def plain(layer):
        return (not layer.training and getattr(layer, "_combined_linear", None) is None
                and not layer._forward_hooks and not layer._forward_pre_hooks
                and not any(getattr(layer, k + "_lowvram_function", None) is not None or
                            getattr(layer, k + "_function", ()) for k in ("weight", "bias")))

    def run(self, executor, x, args, kwargs, layers, ops):
        torch = self.torch
        first = self.key is None
        self.discovery = Discovery() if first else None
        self.recent = None
        self.hits = self.checks = self.transient_bytes = self.invalidations = 0
        types = (torch.nn.Linear, ops.manual_cast.Linear, ops.disable_weight_init.Linear)
        try:
            with ExitStack() as scope:
                for owner, weights in enumerate(layers):
                    for layer in weights:
                        if not first and layer not in self.entries:
                            continue
                        if type(layer) not in types or "forward" in vars(layer) or not self.plain(layer):
                            continue
                        f = partial(self.call, layer.forward, layer, owner)
                        layer.forward = f
                        scope.callback(delattr, layer, "forward")
                # Track PyTorch mutations for tensors created during this pass.
                # With inference tensors or an unknown version we compare every use.
                mode = torch.inference_mode(False) if self.versioned else nullcontext()
                with mode, torch.no_grad():
                    result = executor(x, *args, **kwargs)
                logging.info("vrs-reuse entries=%d hits=%d checks=%d bytes=%d temporary=%d",
                             len(self.entries), self.hits, self.checks, self.used, self.transient_bytes)
                return result
        finally:
            self.discovery = self.recent = None

    def call(self, original, layer, owner, *args, **kwargs):
        torch = self.torch
        if len(args) != 1 or kwargs:
            return original(*args, **kwargs)
        x = args[0]
        if (type(x) is not torch.Tensor or x.dtype != torch.bfloat16 or x.device.type != "cuda" or x.ndim == 0
                or not x.is_contiguous() or not x.numel() or torch.is_autocast_enabled()):
            return original(x)
        if self.discovery is not None and not self.discovery.shared(owner, x):
            return original(x)
        if self.key is None:
            size = x.numel() * x.element_size()
            if size > self.budget // 4 or torch.cuda.mem_get_info(x.device)[0] < self.budget + (256 << 20):
                return original(x)
            self.key = x.clone()
            self.used = size
        version = self.version(x) if self.versioned else None
        if (version is None or self.recent is None or self.recent[0] is not x
                or self.recent[1] != version):
            self.checks += 1
            self.recent = (x, version, same_storage_value(torch, x, self.key))
        if not self.recent[2]:
            self.invalidations += 1
            return original(x)
        prior = self.entries.get(layer)
        if prior is not None:
            weight, bias, w_version, b_version, cached = prior
            if (layer.weight is not weight or layer.bias is not bias or not self.plain(layer)
                    or self.version(weight) != w_version or self.version(bias) != b_version):
                return original(x)
            self.hits += 1
            return cached.clone()
        output = self.project_once(layer, x, original)
        if type(output) is not torch.Tensor:
            return output
        size = output.numel() * output.element_size()
        if (not size or size > self.budget or not self.plain(layer)
                or output.device != x.device or output.dtype != x.dtype or not output.is_contiguous()):
            return output
        cost = sum(p.numel() * p.element_size() for p in (layer.weight, layer.bias) if p is not None)
        drop = victims(self.retained, self.used + size - self.budget, cost)
        if drop is not None:
            for other in drop:
                del self.entries[other]
                self.used -= self.retained.pop(other)[0]
            self.entries[layer] = (layer.weight, layer.bias, self.version(layer.weight),
                                   self.version(layer.bias), output.clone())
            self.retained[layer] = (size, cost)
            self.used += size
        return output
