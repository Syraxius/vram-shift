/* Opt-in Windows driver API. A caller must enumerate the base address of
 * EVERY allocation accessed, including indirect references. Only standalone
 * kernels on explicit nonblocking streams, with no CPU dependency, may opt
 * in. Opaque launches and CUDA graphs always use the ordinary closed gate.
 * The DLL never infers dependencies from kernel arguments or past order. */
#define MAX_LAYER_INPUTS 64
static size_t layer_checked, layer_inputs;
static CUdeviceptr layer_first[MAX_LAYER_INPUTS];

/* Gate held. The table is immutable during the restore. The tail contains
 * resident allocations. Unrecognized addresses must wait for full reopen. */
static int layer_ready(const CUdeviceptr *bases, unsigned n) {
    if (!layer_checked) return 0;
    for (unsigned k = 0; k < n; ++k) {
        if (cold_present(bases[k])) continue;
        size_t i = 0;
        while (i < count + held && blocks[i].ptr != bases[k]) ++i;
        if (i == count + held || (i >= layer_checked && i < count)) return 0;
    }
    return 1;
}

/* Same argument order as cuLaunchKernel through kernelParams, followed by
 * the dependency list and an optional count of still-pending allocations. */
__declspec(dllexport) CUresult CUDAAPI VRAMShiftLaunchLayerV1(
        CUfunction f, unsigned gx, unsigned gy, unsigned gz,
        unsigned bx, unsigned by, unsigned bz, unsigned shared, CUstream stream,
        void **args, const CUdeviceptr *bases, unsigned n, unsigned *pending) {
    if (!output) return CUDA_ERROR_NOT_INITIALIZED; /* Loaded without injection. */
    if (!bases || !n || n > MAX_LAYER_INPUTS || !stream ||
        stream == CU_STREAM_LEGACY || stream == CU_STREAM_PER_THREAD) return CUDA_ERROR_INVALID_VALUE;
    CUdeviceptr deps[MAX_LAYER_INPUTS];
    memcpy(deps, bases, n * sizeof(*bases));
    for (unsigned i = 0; i < n; ++i) if (!deps[i]) return CUDA_ERROR_INVALID_VALUE;
    if (pending) *pending = 0;
    AcquireSRWLockExclusive(&gate);
    while (!running) {
        if (!requested) {
            requested = 1;
            memcpy(layer_first, deps, n * sizeof(*deps));
            layer_inputs = n;
            send_line("need\n");
        }
        if (layer_checked) {
            CUcontext current = NULL;
            if (real_CtxGetCurrent(&current) != CUDA_SUCCESS || current != context) {
                ReleaseSRWLockExclusive(&gate);
                return CUDA_ERROR_INVALID_CONTEXT;
            }
            unsigned index = (layer_checked < count && !incompatible) +
                2u * (n > 0) + 4u * layer_ready(deps, n);
            if (layer_gate[index]) {
                if (pending) *pending = (unsigned)(count - layer_checked);
                admit_call(1);
                CUresult rc = real_LaunchKernel(f, gx, gy, gz, bx, by, bz, shared, stream, args, NULL);
                leave();
                return rc;
            }
        }
        // A later layer can steer the next batch while an upload is in
        // flight. Only one bounded hint is queued. Every waiter rechecks
        // the complete dependency list after each publication.
        if (layer_checked && !layer_inputs && !incompatible) {
            memcpy(layer_first, deps, n * sizeof(*deps));
            layer_inputs = n;
        }
        if (!SleepConditionVariableSRW(&changed, &gate, INFINITE, 0)) fault("layer-wait", GetLastError());
    }
#ifdef NVSB_APP
    if (remote_mode) {
        admit_call(1);
        for (unsigned i = 0; i < n; ++i) remote_access(deps[i], SIZE_MAX);
        CUresult rc = real_LaunchKernel(f, gx, gy, gz, bx, by, bz, shared, stream, args, NULL);
        leave();
        return rc;
    }
#endif
    ReleaseSRWLockExclusive(&gate);
    return track_LaunchKernel(f, gx, gy, gz, bx, by, bz, shared, stream, args, NULL);
}

/* Only reorder the untouched suffix under the gate, between completed
 * batches. A published prefix and retained handles stay in place. */
static size_t prioritize_layer(size_t first) {
    for (size_t k = 0; k < layer_inputs; ++k) {
        for (size_t i = first; i < count; ++i) {
            if (blocks[i].ptr != layer_first[k]) continue;
            Block b = blocks[i];
            blocks[i] = blocks[first];
            blocks[first++] = b;
            break;
        }
    }
    layer_inputs = 0;
    return first;
}

/* Map all or roll back before issuing ANY kernel. Publish only fully
 * verified blocks, and restore access rights before allowing a reader.
 * No context-wide wait after the first layer has been admitted. */
static void restore_layers(size_t first) {
    size_t start = 0, end = first ? first : 1;
    while (start < count) {
        ReleaseSRWLockExclusive(&gate);
        pipeline_range(TRANSFER_SLOTS, start, end);
#ifdef NVSB_APP
        check_tags(start, end);
#endif
        protect_range(start, end);
        AcquireSRWLockExclusive(&gate);
        layer_checked = end < count ? end : 0;
        if (layer_checked) WakeAllConditionVariable(&changed);
        start = end;
        end = prioritize_layer(start);
        if (end == start) ++end;
    }
}
