/* Both submission gates stay shut. Release a verified-save prefix first,
 * then let the waiting process use at most the bytes already unmapped.
 * Its application cannot execute until it receives a normal grant. */
static size_t spill_prefix(void) {
    size_t total = 0, released = 0;
    for (size_t i = 0; i < count; i++) total += blocks[i].span;
    /* Keep at least half the save available for overlap. Large unsplit
       mappings may have to wait until the final unmap. */
    for (size_t i = 0; i < count && spilled + 1 < count; i++) {
        if (blocks[i].span > total / 2 - released) continue;
        released += blocks[i].span;
        Block b = blocks[spilled];
        blocks[spilled++] = blocks[i];
        blocks[i] = b;
    }
    save_range(0, spilled);
    for (size_t i = 0; i < spilled; i++) unmap_checked(&blocks[i]);
    return released;
}

/* Rolling requests carry a cumulative physical byte limit. A repeated
 * limit can never free a second group or buy additional device memory. */
static size_t spilled_bytes, issued_bytes;
static size_t spill_window(size_t limit) {
    if (limit <= spilled_bytes) fault("window-order", -1);
    size_t start = spilled;
    for (size_t i = start; i < count && spilled + 1 < count; i++) {
        if (blocks[i].span > limit - spilled_bytes) continue;
        spilled_bytes += blocks[i].span;
        Block b = blocks[spilled];
        blocks[spilled++] = blocks[i];
        blocks[i] = b;
    }
    save_range(start, spilled);
    for (size_t i = start; i < spilled; i++) unmap_checked(&blocks[i]);
    return spilled_bytes;
}

static size_t preload_prefix(size_t limit) {
#ifdef NVSB_APP
    if (backing.threshold) return 0; /* Recommit before any upload. */
#endif
    CUDA(real_CtxPushCurrent(context));
    size_t first = preloaded, used = 0;
    for (size_t i = 0; i < first; ++i) used += blocks[i].span;
    if (used > limit) fault("preload-budget", -1);
    if (pool_init()) {
        for (size_t i = first; i < count; i++) {
            if (blocks[i].span > limit - used) continue;
            used += blocks[i].span;
            Block b = blocks[preloaded];
            blocks[preloaded++] = blocks[i];
            blocks[i] = b;
        }
        if (first == preloaded) {
            /* No complete mapping fits the new allowance. */
        } else if (map_range(first, preloaded)) {
            restoring_first = first;
            restoring_end = preloaded;
            parallel_copy(0);
            CUDA(real_CtxSynchronize());
            check_tags(first, preloaded);
            for (size_t i = first; i < preloaded; i++) stats.early += blocks[i].request;
        } else {
            preloaded = 0;
            stats.early = stats.checked = 0;
            used = 0;
        }
    }
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    return used;
}

static void cancel_preload(void) {
    issued_bytes = 0;
    if (!preloaded) return;
    CUDA(real_CtxPushCurrent(context));
    while (preloaded) unmap_checked(&blocks[--preloaded]);
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    stats.early = stats.checked = 0;
}
