/* Optional, explicitly budgeted host extension for private cuMemAlloc.
 * The host suffix is always GPU-accessible and never earns VRAM credit.
 * It stays mapped during park just like a caller-owned mapped RAM buffer.
 * Only the device prefix participates in the normal snapshot lifecycle.
 * All access to this table is under the allocation lock. */
typedef struct {
    CUdeviceptr base;
    size_t prefix, tail;
} Extension;
static Extension extensions[MAX_BLOCKS];
static size_t extension_count, host_limit, host_used;

static size_t extension_room(void) {
    return host_limit - host_used;
}

/* Leave room for scratch pools which specifically request device handles.
 * This is a preference, never a deduction from the advertised capacity.
 * Use the entire device allowance if the preferred split cannot fit. */
static size_t device_prefix(CUdevice device, size_t span) {
    size_t room = (remaining(device) / gran) * gran;
    size_t reserve = CAP / 8;
    if (reserve > (1ull << 30)) reserve = 1ull << 30;
    if (reserve > host_limit / 2) reserve = host_limit / 2;
    reserve -= reserve % gran;
    if (span > room || room - span < reserve) {
        for (size_t i = 0; i < count && reserve; ++i) {
            if (!blocks[i].direct) continue;
            reserve -= blocks[i].span < reserve ? blocks[i].span : reserve;
        }
        size_t preferred = room > reserve ? room - reserve : 0;
        preferred -= preferred % gran;
        if (span > preferred && span - preferred <= extension_room()) return preferred;
    }
    return room < span ? room : span;
}

/* A CPU-backed suffix can span the whole allocation. No exported or
 * caller-owned handles. Map both parts before publishing a pointer. */
static CUresult extend_allocation(CUdeviceptr *out, size_t span, size_t prefix,
                                  CUcontext ctx, CUdevice device) {
    if (!remote_mode || !host_limit || gpu_count != 1 || incompatible || captures || graphs ||
        extension_count == MAX_BLOCKS || !gran) return CUDA_ERROR_OUT_OF_MEMORY;
    size_t unit = 0;
    if (real_MemGetAllocationGranularity(&unit, &host_prop, CU_MEM_ALLOC_GRANULARITY_MINIMUM)
        != CUDA_SUCCESS || !unit || gran % unit) return CUDA_ERROR_OUT_OF_MEMORY;
    if (prefix > remaining(device) || prefix % gran || span <= prefix || span - prefix > extension_room() || (prefix && count == MAX_BLOCKS))
        return CUDA_ERROR_OUT_OF_MEMORY;
    size_t tail = span - prefix;
    CUdeviceptr base;
    CUresult rc = real_MemAddressReserve(&base, span, 0, 0, 0);
    if (rc != CUDA_SUCCESS) return rc;
    CUmemGenericAllocationHandle handle;
    rc = real_MemCreate(&handle, tail, &host_prop, 0);
    if (rc != CUDA_SUCCESS) goto cancel;
    CUmemLocation gpu = prop.location;
    gpu.id = device;
    int mapped = remote_alias(base + prefix, tail, handle, gpu);
    CUDA(real_MemRelease(handle));
    if (!mapped) {
        rc = CUDA_ERROR_OUT_OF_MEMORY;
        goto cancel;
    }
    if (prefix) {
        Block b = { .origin=ctx, .device=device, .allocation=base, .ptr=base,
                    .span=prefix, .request=prefix };
        rc = make_snapshot(&b);
        if (rc == CUDA_SUCCESS) {
            rc = map_block(&b);
            if (rc != CUDA_SUCCESS) drop_snapshot(&b);
        }
        if (rc != CUDA_SUCCESS) {
            CUDA(real_MemUnmap(base + prefix, tail));
            goto cancel;
        }
        blocks[count++] = b;
        device_charge[device] += prefix;
        charge += prefix;
        bytes += prefix;
    }
    extensions[extension_count++] = (Extension){base, prefix, tail};
    host_used += tail;
    context = ctx;
    *out = base;
    return CUDA_SUCCESS;
cancel:
    CUDA(real_MemAddressFree(base, span));
    return rc;
}

static size_t extension_index(CUdeviceptr ptr) {
    size_t i = 0;
    while (i < extension_count && extensions[i].base != ptr) ++i;
    return i;
}

static void free_extension(size_t index) {
    Extension e = extensions[index];
    CUDA(real_CtxSynchronize());
    if (e.prefix) {
        size_t i = 0;
        while (i < count && blocks[i].ptr != e.base) ++i;
        if (i == count || blocks[i].allocation != e.base || blocks[i].span != e.prefix)
            fault("extension-prefix", -1);
        Block b = blocks[i];
        CUDA(real_MemUnmap(e.base, e.prefix));
        drop_snapshot(&b);
        device_charge[b.device] -= e.prefix;
        charge -= e.prefix;
        bytes -= e.prefix;
        blocks[i] = blocks[--count];
    }
    CUDA(real_MemUnmap(e.base + e.prefix, e.tail));
    CUDA(real_MemAddressFree(e.base, e.prefix + e.tail));
    host_used -= e.tail;
    extensions[index] = extensions[--extension_count];
    if (!count && pool.chunk) pool_destroy();
}
