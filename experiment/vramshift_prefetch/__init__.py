"""Development-only prefetch comparison for an isolated, single-user ComfyUI."""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from functools import partial
import logging

from .planner import Forward, Successors, cold_groups
from .reuse import ProjectionMemo
from .schedule import Calibration, compile_plan

POLICIES = ("demand", "inspect", "learned", "hybrid")
REPEAT = ("repeat", "repeat-stream")
REUSE = ("reuse", "reuse-check", "reuse-wide", "child-reuse", "temporary", "child-cold", "child-plan") + REPEAT
MODES = POLICIES + tuple("child-" + p for p in POLICIES) + ("miss-test",) + REUSE


def inspect_stack(net, torch, children=False):
    """Use topology, never the model name or a particular block class."""
    candidates = []
    for group in net.modules():
        if not isinstance(group, torch.nn.ModuleList) or len(group) < 4:
            continue
        if len(set(map(type, group))) != 1 or len(set(group)) != len(group):
            continue
        layers = [[m for m in block.modules() if hasattr(m, "_v")] for block in group]
        if not all(layers):
            continue
        flat = [m for layer in layers for m in layer]
        if len(set(flat)) != len(flat):
            continue
        if any(getattr(m, "_combined_linear", None) is not None or
               any(getattr(m, key + "_lowvram_function", None) is not None or
                   getattr(m, key + "_function", ()) for key in ("weight", "bias"))
               for m in flat):
            continue
        candidates.append((group, layers))
    if len(candidates) != 1:
        raise ValueError("Expected a single independent stack of repeated dynamic blocks")
    group, layers = candidates[0]
    if not children:
        return group, layers
    checkpoints, weights = [], []
    for block, layer in zip(group, layers):
        remaining = set(layer)
        for child in block.children():
            owned = [m for m in child.modules() if m in remaining]
            if owned:
                checkpoints.append(child)
                weights.append(owned)
                remaining.difference_update(owned)
        if remaining:
            raise ValueError("Child groups do not cover the entire block")
    return checkpoints, weights


class PrefetchTest:
    CATEGORY = "VRAMShift/Experiment"
    RETURN_TYPES = ("MODEL",)
    FUNCTION = "patch"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",), "policy": (list(MODES),)}}

    def patch(self, model, policy):
        import torch
        from comfy import memory_management, model_management as mm, model_prefetch, ops
        from comfy.patcher_extension import WrappersMP

        if (not model.is_dynamic() or model_prefetch.diffusion_graphs_enabled()
                or mm.NUM_STREAMS < 2 or policy not in MODES):
            raise ValueError("Use eager dynamic loading and at least two offload streams")
        session = ContextVar("prefetch_trial", default=None)
        net = model.model.diffusion_model
        # Explicit single-user mode only. One frozen model, one prompt snapshot.
        saved = {}

        def sample(executor, *args, **kwargs):
            state = {"history": Successors()}
            token = session.set(state)
            try:
                result = executor(*args, **kwargs)
                memo = state.get("memo")
                if policy in REPEAT and memo is not None and memo.entries and memo.hits:
                    saved.update(memo=memo, identity=state["identity"])
                return result
            except BaseException:
                saved.clear()
                raise
            finally:
                session.reset(token)

        def forward(executor, x, *args, **kwargs):
            state = session.get()
            device = x.device
            patcher = model.model.current_patcher
            opts = kwargs.get("transformer_options", {})
            if (state is None or device.type != "cuda" or torch.is_grad_enabled()
                    or torch.compiler.is_compiling() or torch.cuda.is_current_stream_capturing()
                    or patcher is None or not patcher.is_dynamic() or patcher.patches
                    or getattr(patcher, "hook_patches", None)
                    or opts.get("patches") or opts.get("patches_replace")):
                raise RuntimeError("Use an isolated unpatched eager CUDA sampling run")
            if "stack" not in state:
                state["stack"] = inspect_stack(net, torch, policy.startswith("child-"))
            group, layers = state["stack"]
            full = layers
            calibration = None
            memo = None
            if policy in REUSE:
                if policy in REPEAT and "identity" not in state:
                    identity = (patcher.patches_uuid, model.model.current_weight_patches_uuid,
                                device, x.dtype, torch.get_float32_matmul_precision())
                    state["identity"] = identity
                    prior = saved.pop("memo", None)
                    if prior is not None and saved.get("identity") == identity and prior.reusable(device):
                        state["memo"] = prior
                    saved.clear()
                if "memo" not in state:
                    budget = (512 if policy in ("reuse", "reuse-check") else 896) << 20
                    state["memo"] = ProjectionMemo(torch, policy != "reuse-check", budget,
                                                   transient=policy in ("temporary", "repeat-stream"))
                memo = state["memo"]
                if policy in ("child-cold", "child-plan") and memo.key is not None:
                    cold = cold_groups(layers, memo.entries)
                    if policy == "child-plan":
                        shape = (device, tuple(x.shape), x.dtype)
                        if "trace" not in state and len(group) <= 4096:
                            state["shape"] = shape
                            calibration = Calibration(torch, device, len(group))
                        elif state.get("trace") and state["shape"] == shape:
                            free = torch.cuda.mem_get_info(device)[0]
                            budget = min(512 << 20, max(0, free - (384 << 20)))
                            selected, score = compile_plan(state["trace"], budget)
                            logging.info("vrs-plan prediction groups=%d saved_us=%d budget=%d",
                                         len(selected), score, budget)
                            cold = set(selected)
                        else:
                            cold = set()
                    if calibration is None and not cold:
                        return memo.run(executor, x, args, kwargs, layers, ops)
                    # A one-group lookahead requires the predecessor hook too.
                    hooks = sorted(cold | {i - 1 for i in cold if i})
                    if calibration is None:
                        group = [group[i] for i in hooks]
                        layers = [layers[i] if i in cold else [] for i in hooks]
                        logging.info("vrs-residency cold=%d hooks=%d", len(cold), len(hooks))
                elif policy != "child-reuse":
                    result = memo.run(executor, x, args, kwargs, layers, ops)
                    if policy in REPEAT and memo.invalidations:
                        state.pop("memo", None)
                    return result
            metrics = [0, 0]

            @contextmanager
            def acquire(index):
                block, modules = group[index], layers[index]
                if (hasattr(block, "_v_blocks_faulted") or
                        any(hasattr(m, "_prefetch") for m in modules)):
                    raise RuntimeError("Another prefetcher already owns this block")
                # Don't transfer a layer we expect to skip. A cache miss will
                # demand-load it using the original, unprefetched forward.
                if memo is not None:
                    modules = [m for m in modules if m not in memo.entries]
                    if not modules:
                        yield lambda: None
                        return
                try:
                    stream = ops.cast_modules_with_vbar(modules, None, device, None, True)
                    if calibration is not None and stream is not None:
                        calibration.staging[index] = sum(
                            memory_management.vram_aligned_size([m.weight, m.bias]) for m in modules
                            if not m._prefetch["resident"])
                    if not modules[0]._pin_state["fast_disk"]:
                        mm.ensure_pin_registerable(sum(
                            memory_management.vram_aligned_size([m.weight, m.bias]) for m in modules))
                    metrics[0] += 1
                    metrics[1] += int(stream is not None)
                    used = False

                    def wait():
                        nonlocal used
                        mm.sync_stream(device, stream)
                        used = True

                    yield wait
                    if stream is not None:
                        if not used:
                            stream.synchronize()
                        stream.wait_stream(mm.current_stream(device))
                except BaseException:
                    torch.cuda.synchronize(device)
                    raise
                finally:
                    model_prefetch.cleanup_prefetched_modules(block, modules)

            predictor = "inspect" if memo is not None else policy.removeprefix("child-")
            if calibration is not None:
                predictor = "demand"
            plan = Forward(len(group), predictor, state["history"], acquire)

            def before(i, module, inputs):
                if calibration is not None:
                    calibration.before(i)
                plan.before(i)
                if calibration is not None:
                    calibration.ready()

            def after(i, module, inputs, result):
                if calibration is not None:
                    calibration.done()
                plan.after(i)

            with ExitStack() as stack:
                stack.callback(plan.close)
                for i, block in enumerate(group):
                    stack.callback(block.register_forward_pre_hook(partial(before, i)).remove)
                    stack.callback(block.register_forward_hook(partial(after, i)).remove)
                try:
                    out = (executor(x, *args, **kwargs) if memo is None
                           else memo.run(executor, x, args, kwargs, full, ops))
                except BaseException:
                    # Make cancellation safe even if an op failed after enqueueing.
                    torch.cuda.synchronize(device)
                    raise
            if calibration is not None:
                state["trace"] = calibration.finish()
                logging.info("vrs-calibration %s", state["trace"])
            logging.info("vrs-plan %s blocks=%d calls=%d hits=%d misses=%d stages=%d streamed=%d",
                         policy, len(group), plan.requests, plan.hits, plan.misses, *metrics)
            return out

        patched = model.clone()
        patched.add_wrapper_with_key(WrappersMP.SAMPLER_SAMPLE, "vramshift.trace", sample)
        patched.add_wrapper_with_key(WrappersMP.DIFFUSION_MODEL, "vramshift.prefetch", forward)
        return (patched,)


NODE_CLASS_MAPPINGS = {"VRAMShiftPrefetchTest": PrefetchTest}
