/* Ordinary cuMemAlloc emulation uses VMM, which needs explicit peer access.
 * A successful enable/disable applies to current mappings and future ones.
 * Direct cuMemCreate mappings retain only the application's own descriptors. */
static PFN_cuCtxEnablePeerAccess real_CtxEnablePeerAccess;
static PFN_cuCtxDisablePeerAccess real_CtxDisablePeerAccess;

static CUresult peer_access(CUcontext target, unsigned flags, int enable) {
    enter();
    AcquireSRWLockExclusive(&gate);
    observe_context(target);
    ReleaseSRWLockExclusive(&gate);
    AcquireSRWLockExclusive(&heap);
    CUresult rc = enable ? real_CtxEnablePeerAccess(target, flags) : real_CtxDisablePeerAccess(target);
    if (rc != CUDA_SUCCESS) return vmm_leave(rc);
    CUdevice reader, owner;
    if (real_CtxGetDevice(&reader) || !allowed_device(reader) || real_CtxPushCurrent(target)) {
        hold_residency("unknown peer context");
        return vmm_leave(rc);
    }
    CUcontext popped;
    int known = real_CtxGetDevice(&owner) == CUDA_SUCCESS && allowed_device(owner);
    CUDA(real_CtxPopCurrent(&popped));
    if (!known || popped != target || owner == reader) {
        hold_residency("unknown peer device");
        return vmm_leave(rc);
    }
    CUmemAccessDesc access = { .location = prop.location, .flags = enable ?
        CU_MEM_ACCESS_FLAGS_PROT_READWRITE : CU_MEM_ACCESS_FLAGS_PROT_NONE };
    access.location.id = reader;
    U64 bit = 1ull << reader;
    for (size_t i=0; i<count; ++i) {
        Block *b = &blocks[i];
        if (b->origin != target || b->direct) continue;
        rc = real_MemSetAccess(b->ptr,b->span,&access,1);
        if (rc != CUDA_SUCCESS) {
            hold_residency("peer access update");
            return vmm_leave(rc);
        }
        if (enable) b->peer_write |= bit;
        else b->peer_write &= ~bit;
    }
    if (enable) peers[owner] |= bit;
    else peers[owner] &= ~bit;
    return vmm_leave(rc);
}
static CUresult CUDAAPI track_CtxEnablePeerAccess(CUcontext target, unsigned flags) {
    return peer_access(target,flags,1);
}
static CUresult CUDAAPI track_CtxDisablePeerAccess(CUcontext target) {
    return peer_access(target,0,0);
}
