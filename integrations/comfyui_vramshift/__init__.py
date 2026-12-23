"""Optional Wan 2.1 text projection cache and dynamic weight staging for ComfyUI."""
from contextlib import contextmanager
from contextvars import ContextVar
import copy
import logging

from .pipeline import Pipeline, prepare_cache


class VRAMShiftWan:
    CATEGORY = "VRAMShift"
    RETURN_TYPES = ("MODEL",)
    FUNCTION = "patch"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",)}}

    def patch(self, model):
        import torch
        from comfy import memory_management, model_management as mm, model_prefetch, ops
        from comfy.ldm.wan.model import WanModel, WanAttentionBlock, WanT2VCrossAttention
        from comfy.patcher_extension import WrappersMP

        net = model.model.diffusion_model
        dynamic = model.is_dynamic()
        if (type(net) is not WanModel or model_prefetch.diffusion_graphs_enabled()
                or (dynamic and mm.NUM_STREAMS < 2)
                or any(type(b) is not WanAttentionBlock or type(b.cross_attn) is not WanT2VCrossAttention
                       for b in net.blocks)):
            raise ValueError("Use standard Wan text-to-video, diffusion graphs disabled "
                             "and at least two offload streams for dynamic VRAM.")
        opts = model.model_options.get("transformer_options", {})
        if (model.patches or opts.get("patches_replace", {}).get("dit")
                or opts.get("patches")):
            raise ValueError("Wan staging requires unpatched blocks.")
        active = ContextVar("wan_pipeline", default=None)
        session = ContextVar("wan_projections", default=None)

        def sample(executor, *args, **kwargs):
            token = session.set({})
            try:
                return executor(*args, **kwargs)
            finally:
                session.reset(token)

        # A local view keeps the original module tree and its state dict intact.
        def view(module, **children):
            local = copy.copy(module)
            local._modules = {**module._modules, **children}
            return local

        class Projection(torch.nn.Module):
            def __init__(self, key, linear):
                super().__init__()
                self.key = key
                self.linear = linear

            def forward(self, text):
                cache = session.get()
                if self.key not in cache:
                    projected = self.linear(text)
                    if (projected.shape == text.shape and projected.dtype == text.dtype
                            and projected.device == text.device
                            and projected.untyped_storage().nbytes() == text.numel() * text.element_size()):
                        cache[self.key] = projected
                    return projected
                return cache[self.key]

        @contextmanager
        def acquire(index, device):
            if not dynamic:
                # Comfy's static loader owns the entire transfer lifetime.
                yield lambda: None
                return
            block = net.blocks[index]
            skip = set()
            if active.get().reuse:
                for name in ("k", "v"):
                    if (index, name) in session.get():
                        skip.add(getattr(block.cross_attn, name))
            modules = [m for m in block.modules() if hasattr(m, "_v") and m not in skip]
            if not modules or any(hasattr(m, "_prefetch") for m in modules):
                raise RuntimeError("Cannot acquire exclusive Wan block pins")
            if any(getattr(m, "_combined_linear", None) is not None or
                   getattr(m, "weight_lowvram_function", None) is not None or
                   getattr(m, "bias_lowvram_function", None) is not None
                   for m in modules):
                raise RuntimeError("Wan staging requires independent, unpatched weights")
            # Use Comfy's own allocations, weight casts and offload streams. Defer
            # the compute-stream wait until this block is actually about to run.
            stream = None
            try:
                stream = ops.cast_modules_with_vbar(modules, None, device, None, True)
                if not modules[0]._pin_state["fast_disk"]:
                    mm.ensure_pin_registerable(sum(
                        memory_management.vram_aligned_size([m.weight, m.bias]) for m in modules))
                used = False

                def wait():
                    nonlocal used
                    mm.sync_stream(device, stream)
                    used = True

                yield wait
                if not used and stream is not None:
                    stream.synchronize()
                if stream is not None:
                    stream.wait_stream(mm.current_stream(device))
            except BaseException:
                # Also cover partial casts and cancellation with an unused successor.
                torch.cuda.synchronize(device)
                raise
            finally:
                model_prefetch.cleanup_prefetched_modules(block, modules)

        def forward(executor, x, *args, **kwargs):
            patcher = model.model.current_patcher
            if (patcher is None or patcher.patches or patcher.is_dynamic() != dynamic
                    or getattr(patcher, "hook_patches", None)):
                raise RuntimeError("Wan weights or loading mode changed after the staging node")
            if (x.device.type != "cuda" or torch.is_grad_enabled()
                    or torch.compiler.is_compiling() or torch.cuda.is_current_stream_capturing()):
                raise RuntimeError("Wan staging requires eager CUDA inference")
            pipeline = Pipeline(len(net.blocks), lambda i: acquire(i, x.device))
            token = active.set(pipeline)
            try:
                return executor(x, *args, **kwargs)
            finally:
                active.reset(token)
                pipeline.close()

        def invoke(args, extra):
            options = args["transformer_options"]
            if bool(options.get("prefetch_dynamic_vbars")) != dynamic or options.get("patches"):
                raise RuntimeError("Wan staging requires the original unpatched loading mode")
            index = options["block_index"]
            pipeline = active.get()
            if index == 0:
                pipeline.reuse = prepare_cache(session.get(), args["txt"], len(net.blocks), torch)
                pipeline.text = args["txt"]
            if not pipeline.reuse:
                return pipeline.run(index, lambda: extra["original_block"](args))
            if args["txt"] is not pipeline.text:
                raise RuntimeError("Conditioning changed within a Wan forward")
            block = net.blocks[index]
            attn = block.cross_attn
            local = view(block, cross_attn=view(
                attn, k=Projection((index, "k"), attn.k), v=Projection((index, "v"), attn.v)))
            return pipeline.run(index, lambda: {"img": local(
                args["img"], context=args["txt"], e=args["vec"], freqs=args["pe"],
                context_img_len=None, transformer_options=options)})

        patched = model.clone()
        patched.add_wrapper_with_key(WrappersMP.SAMPLER_SAMPLE, "vramshift.wan", sample)
        patched.add_wrapper_with_key(WrappersMP.DIFFUSION_MODEL, "vramshift.wan", forward)
        for index in range(len(net.blocks)):
            patched.set_model_patch_replace(invoke, "dit", "double_block", index)
        logging.info("VRAMShift Wan projection cache, one-block lookahead %s", dynamic)
        return (patched,)


NODE_CLASS_MAPPINGS = {"VRAMShiftWan": VRAMShiftWan}
NODE_DISPLAY_NAME_MAPPINGS = {"VRAMShiftWan": "VRAMShift · Stage Wan weights"}
