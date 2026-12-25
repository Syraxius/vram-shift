/* Snapshot storage for every reclaimable mapping was reserved before
 * the split. Keep complete, dense regions first. No mapping is re-created
 * or aliased for this optimization. The skipped suffix stays authoritative. */
static int window_order(const void *a, const void *b) {
    const Block *x = a, *y = b;
    if (!!x->sparse != !!y->sparse) return x->sparse ? 1 : -1;
    return (x->ptr > y->ptr) - (x->ptr < y->ptr);
}

static void window_keep(void) {
    U64 limit = window_limit(CAP), mine = window_mib(window_peak);
    if (!window_large(limit, mine) || !count || held || seat || solo || after_growth ||
        !ordinary_waiter() || charge < (limit << 19)) return;
    U64 room = window_keep_limit(window_room(limit, mine, window_peer(limit)));
    if (!room) return;
    window_signal = AUTO_OPEN("return-recall");
    window_space = AUTO_OPEN("return-space");
    if (!FILE_OK(window_signal) || probe_lock(window_signal, 0) != 0 ||
        !window_edge(window_space, limit, room, 1)) goto cancel;
    size_t free_bytes = room << 20;
    qsort(blocks, count, sizeof(Block), window_order);
    /* Choose before moving any blocks. The swap pass preserves membership
     * and can reorder either part. Free and remap use allocation identity. */
    for (size_t i = 0; i < count; ++i) {
        Block *b = &blocks[i];
        b->skip = b->span <= free_bytes;
        if (b->skip) free_bytes -= b->span;
    }
    for (size_t i = count; i--;) {
        if (!blocks[i].skip) continue;
        Block b = blocks[i];
        blocks[i] = blocks[--count];
        blocks[count] = b;
        blocks[count].skip = 0;
        ++held;
        ++retained;
    }
    if (retained) {
        window_since = GetTickCount64();
        return;
    }
cancel:
    window_close(&window_space);
    window_close(&window_signal);
}

/* The control thread owns one staging area, never visible to calls.
 * Only two clients in this automatic session may keep one. No slice is
 * released or reused while a parked mapping still depends on it. */
static AutoFile host_slot = INVALID_HANDLE_VALUE;
static unsigned char *host_stage;
static size_t host_size, host_used;
static U64 host_time;

static void window_reserve(U64 wanted) {
    MEMORYSTATUSEX m = { .dwLength = sizeof m };
    if (host_stage || !wanted || !GlobalMemoryStatusEx(&m)) return;
    U64 cap = window_credit(m.ullAvailPhys, m.ullAvailPageFile);
    if (cap > wanted) cap = wanted;
    if (cap < (1ull << 30)) return;
    host_slot = AUTO_OPEN("return-host");
    if (!window_edge(host_slot, 2, 1, 1)) goto fallback;
    void *host = NULL;
    if (real_MemAllocHost(&host, cap) != CUDA_SUCCESS) goto fallback;
    host_time = GetTickCount64();
    host_stage = host;
    host_size = cap;
    return;
fallback:
    window_close(&host_slot);
}

static void window_retire(void) {
    if (!host_stage || host_used) return;
    CUcontext popped;
    CUDA(real_CtxPushCurrent(context));
    CUDA(real_MemFreeHost(host_stage));
    CUDA(real_CtxPopCurrent(&popped));
    if (popped != context) fault("standby-retire", -1);
    window_close(&host_slot);
    host_stage = NULL;
    host_size = 0;
}

/* An allocator which shed most of a large peak may rebuild it on
 * its next turn. Prepare ordinary host storage after releasing the GPU.
 * Never delay a recall, and never require speculative storage to proceed. */
static void window_prepare(void) {
    if (!count || !context || held || host_stage || charge >= window_peak / 2) return;
    U64 need = window_request(window_limit(CAP), window_mib(window_peak));
    if (!need) return;
    CUcontext popped;
    CUDA(real_CtxPushCurrent(context));
    window_reserve(need << 20);
    CUDA(real_CtxPopCurrent(&popped));
    if (popped != context) fault("standby-prepare", -1);
}

/* Drain succeeded and every block already has a fallback. Lend the
 * transfer engine disjoint slices for dense save/verified restore only. */
static void window_pin(void) {
    if (!count) return;
    /* A large exclusive writer can prepare its dense backing on its
     * first save. Delay no later return for a first host registration.
     * This borrows host storage only and grants no VRAM reservation. */
    if (!retained && (seat || solo || after_growth || held ||
                      !window_large(window_limit(CAP), window_mib(window_peak)))) return;
    if (!host_stage && quantum == auto_quantum[2]) {
        U64 need = 0;
        for (size_t i = 0; i < count; ++i)
            if (!blocks[i].sparse && !blocks[i].direct) need += blocks[i].request;
        window_reserve(need);
    }
    if (!host_stage) return;
    for (size_t i = 0; i < count; ++i) {
        Block *b = &blocks[i];
        if (b->pinned || b->sparse || b->direct || b->request % 64 ||
            !window_fits(host_size, host_used, b->request)) continue;
        free(b->snapshot);
        b->snapshot = host_stage + host_used;
        b->valid = 0;
        b->pinned = 1;
        host_used += b->request;
    }
}

/* Only successful restoration makes the host slices disposable again.
 * On a failed mapping the entire prefix, including all slices, survives. */
static void window_detach(void) {
    if (!host_used) return;
    for (size_t i = 0; i < count; ++i) {
        Block *b = &blocks[i];
        if (!b->pinned) continue;
        b->snapshot = NULL;
        b->valid = 0;
        b->pinned = 0;
    }
    host_used = 0;
    host_time = GetTickCount64();
}

/* The worker is fully drained, with its own gate closed. Service pressure
 * even when waiting for the next turn. No application code or peer access.
 * Use ordinary sparse save (not trim_parked, which expects dense snapshots).
 * Publish credit only after all device copies, fences and unmaps complete. */
static void window_service(int force) {
    if (!retained || (!force && GetTickCount64() - window_since < auto_window_ttl &&
                      probe_lock(window_signal, 0) == 0)) return;
    AcquireSRWLockExclusive(&gate);
    if (running || calls || !context || held != retained) fault("standby-state", -1);
    CUDA(real_CtxPushCurrent(context));
    size_t first = count;
    join_backing();
    copied_bytes = 0;
    save_range(first, count);
    for (size_t i = first; i < count; ++i) unmap_checked(blocks+i);
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    if (popped != context) fault("standby-context", -1);
    window_close(&window_space);
    window_close(&window_signal);
    ReleaseSRWLockExclusive(&gate);
}

static int window_queue(AutoFile file, int exclusive) {
    while (retained) {
        if (acquire(file, exclusive, 0)) return 1;
        window_service(GetLastError() != ERROR_LOCK_VIOLATION);
        if (retained) Sleep(2);
    }
    return acquire(file, exclusive, 1);
}
