/* Recreate physical backing and peer permissions at the reserved address. */
static CUresult map_block(Block *b) {
    CUmemGenericAllocationHandle h;
    CUmemAllocationProp home = prop;
    home.location.id = b->device;
    CUmemAccessDesc access[MAX_GPUS] = {{ .location = home.location, .flags = CU_MEM_ACCESS_FLAGS_PROT_READWRITE }};
    size_t n = 1;
    for (size_t i=0; i<gpu_count; ++i) {
        U64 bit = 1ull << i;
        if ((int)i == b->device || !((b->peer_read | b->peer_write) & bit)) continue;
        access[n] = access[0];
        access[n].location.id = (int)i;
        if (!(b->peer_write & bit)) access[n].flags = CU_MEM_ACCESS_FLAGS_PROT_READ;
        n++;
    }
    CUresult rc = real_MemCreate(&h, b->span, &home, 0);
    if (rc != CUDA_SUCCESS) return rc;
    rc = real_MemMap(b->ptr, b->span, 0, h, 0);
    CUDA(real_MemRelease(h));
    if (rc != CUDA_SUCCESS) return rc;
    rc = real_MemSetAccess(b->ptr, b->span, access, n);
    if (rc != CUDA_SUCCESS) CUDA(real_MemUnmap(b->ptr, b->span));
    return rc;
}
