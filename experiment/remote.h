/* Optional single-GPU remote placement. One private HOST_NUMA allocation
 * replaces the ordinary pinned snapshot. Its CPU alias is private to the
 * closed gate. There is no second copy to invalidate after a GPU write. */
#define REMOTE_LIMIT ((size_t)256 << 20)
static size_t remote_reserved;
static int remote_mode, remote_sample, remote_opaque;
static const CUmemAllocationProp host_prop = {
    .type = CU_MEM_ALLOCATION_TYPE_PINNED, .location = {CU_MEM_LOCATION_TYPE_HOST_NUMA, 0}
};

static int remote_alias(CUdeviceptr addr, size_t size, CUmemGenericAllocationHandle handle,
                        CUmemLocation loc) {
    CUmemAccessDesc access = { .location = loc, .flags = CU_MEM_ACCESS_FLAGS_PROT_READWRITE };
    U64 flags = 0;
    if (real_MemMap(addr, size, 0, handle, 0) != CUDA_SUCCESS) return 0;
    if (real_MemSetAccess(addr, size, &access, 1) == CUDA_SUCCESS &&
        real_MemGetAccess(&flags, &loc, addr) == CUDA_SUCCESS && flags == access.flags) return 1;
    CUDA(real_MemUnmap(addr, size));
    return 0;
}

/* Heap held. On unsupported drivers or pressure, use ordinary snapshots.
 * Only aligned, whole, privately allocated device blocks are eligible. */
static int remote_snapshot(Block *b) {
    size_t n = b->request, unit = 0;
    if (!remote_mode || b->direct || b->allocation || n != b->span || n < TILE_BYTES || n % TILE_BYTES ||
        n > REMOTE_LIMIT - remote_reserved || n > pin_limit - pinned_bytes - cold_bytes ||
        real_MemGetAllocationGranularity(&unit, &host_prop, CU_MEM_ALLOC_GRANULARITY_MINIMUM) != CUDA_SUCCESS ||
        !unit || n % unit) return 0;
    CUmemGenericAllocationHandle handle;
    if (real_MemCreate(&handle, n, &host_prop, 0) != CUDA_SUCCESS) return 0;
    CUdeviceptr cpu;
    if (real_MemAddressReserve(&cpu, n, 0, 0, 0) == CUDA_SUCCESS) {
        if (remote_alias(cpu, n, handle, host_prop.location)) {
            b->host_handle = handle;
            b->snapshot = (unsigned char *)(uintptr_t)cpu;
            b->pinned = 1;
            remote_reserved += n;
            pinned_bytes += n;
            return 1;
        }
        CUDA(real_MemAddressFree(cpu, n));
    }
    CUDA(real_MemRelease(handle));
    return 0;
}

static void remote_drop(Block *b) {
    CUdeviceptr cpu = (CUdeviceptr)(uintptr_t)b->snapshot;
    CUDA(real_MemUnmap(cpu, b->span));
    CUDA(real_MemAddressFree(cpu, b->span));
    CUDA(real_MemRelease(b->host_handle));
    pinned_bytes -= b->request;
    remote_reserved -= b->request;
}

/* Called only after admission and before leave(). Bound each sum to the
 * block length. Repeated reads count again, even of the very same byte. */
static void remote_access(CUdeviceptr ptr, size_t bytes_) {
    if (!remote_mode || !ptr || !bytes_) return;
    AcquireSRWLockExclusive(&heap);
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
        if (!b->host_handle || ptr < b->ptr || ptr - b->ptr >= b->request) continue;
        size_t left = b->request - b->accessed;
        b->accessed += bytes_ < left ? bytes_ : left;
        remote_sample = 1;
        break;
    }
    ReleaseSRWLockExclusive(&heap);
}

/* The successful context completion marker covers all admitted work.
 * Unobserved turns, opaque submissions and frequent reuse reset history. */
static void remote_drain(void) {
    if (!remote_mode) return;
    int known = remote_sample && !remote_opaque && !incompatible && !captures && !graphs;
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
        if (!b->host_handle) continue;
        int light = b->accessed <= b->request / 8;
        b->remote_age = b->remote ? b->remote_age + 1 : 0;
        unsigned index = (!b->peer_read && !b->peer_write && !b->direct && b->origin == context)
            + 2u * known + 4u * light + 8u * b->previous_light + 16u * (b->remote_age >= 3);
        b->candidate = remote_gate[index];
        b->previous_light = known && light;
        b->accessed = 0;
    }
    remote_sample = remote_opaque = 0;
}

static size_t remote_bytes(void) {
    size_t total = 0;
    for (size_t i = 0; i < count; ++i)
        if (blocks[i].remote) total += blocks[i].request;
    return total;
}

/* The client VA is reserved and unmapped. Retain the CPU snapshot even
 * on pressure. A failed alias is removed before retrying in VRAM. */
static int remote_restore(Block *b) {
    if (!remote_mode || !b->candidate || !b->valid || !b->host_handle ||
        remote_opaque || incompatible || graphs || captures || b->origin != context ||
        b->peer_read || b->peer_write || b->direct || b->allocation || gpu_count != 1) return 0;
    CUmemLocation gpu = prop.location;
    gpu.id = b->device;
    b->remote = remote_alias(b->ptr, b->span, b->host_handle, gpu);
    if (!b->remote) b->previous_light = b->candidate = 0;
    return b->remote;
}
