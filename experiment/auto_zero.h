/* One CTA per complete 2 MiB tile. A thread may stop at its first nonzero
 * vector. All 256 lanes vote, even those that skipped the remaining bytes.
 * Only a unanimous all-zero vote publishes the one-based tile index.
 * A partial tail is always copied. */
#pragma once
_Static_assert(TILE_BYTES == 2097152 && sizeof(unsigned) == 4, "automatic scan ABI");
static const char auto_zero_ptx[] =
".version 7.0\n.target sm_70\n.address_size 64\n"
".visible .entry vrs_zero(.param .u64 data, .param .u64 output) {\n"
".reg .pred p,f; .reg .b32 tid,bid,i,x,y,z,w;\n"
".reg .b64 base,q,out;\n"
"ld.param.u64 base,[data]; ld.param.u64 out,[output];\n"
"mov.u32 tid,%tid.x; mov.u32 bid,%ctaid.x;\n"
"mad.wide.u32 base,bid,2097152,base; shl.b32 i,tid,4;\n"
"L: cvt.u64.u32 q,i; add.u64 q,base,q;\n"
"ld.global.cg.v4.u32 {x,y,z,w},[q];\n"
"or.b32 x,x,y; or.b32 z,z,w; or.b32 x,x,z;\n"
"setp.ne.u32 f,x,0; @f bra VOTE;\n"
"add.u32 i,i,4096; setp.lt.u32 p,i,2097152; @p bra L;\n"
"VOTE: bar.red.or.pred p,0,f; @p ret;\n"
"setp.ne.u32 p,tid,0; @p ret;\n"
"mad.wide.u32 out,bid,4,out; add.u32 x,bid,1; st.global.u32 [out],x; ret;\n"
"}\n";

/* Only while drained, with the owning context current. Borrow the idle
 * readback buffer until the stream fence. No extra GPU scratch allocation
 * and no assumption that host and device pointers have equal values. */
static size_t *measure_layout(const Block *b) {
    static CUfunction fn;
    static int unavailable;
    size_t tiles = b->request / TILE_BYTES;
    if (unavailable || b->direct || tiles < 8 || b->ptr % 16 ||
        tiles > TILE_BYTES / sizeof(unsigned) || !pool_init() ||
        pool.chunk != TILE_BYTES) return NULL;
    TransferSlot *s = &pool.slots[0];
    if (s->size) fault("scan-slot", -1);
    typedef CUresult (CUDAAPI *DevicePointer)(CUdeviceptr *, void *, unsigned);
    HMODULE lib = GetModuleHandleW(L"nvcuda.dll");
    DevicePointer address = (DevicePointer)(void *)GetProcAddress(lib, "cuMemHostGetDevicePointer_v2");
    CUdeviceptr dst;
    if (!address || address(&dst, s->readback, 0) || !dst) {
        unavailable = 1;
        return NULL;
    }
    if (!fn) {
        CUmodule mod;
        CUfunction kernel;
        unavailable = 1;
        PFN_cuModuleLoadData load = (PFN_cuModuleLoadData)(void *)GetProcAddress(lib, "cuModuleLoadData");
        PFN_cuModuleGetFunction get = (PFN_cuModuleGetFunction)(void *)GetProcAddress(lib, "cuModuleGetFunction");
        if (!load || !get || load(&mod, auto_zero_ptx) || get(&kernel, mod, "vrs_zero"))
            return NULL;
        fn = kernel;
        unavailable = 0;
    }
    memset(s->readback, 0, tiles * sizeof(unsigned));
    void *args[] = { (void *)&b->ptr, &dst };
    CUresult rc = real_LaunchKernel(fn, (unsigned)tiles, 1, 1, 256, 1, 1, 0, s->stream, args, NULL);
    CUDA(real_StreamSynchronize(s->stream));
    if (rc != CUDA_SUCCESS) {
        unavailable = 1;
        return NULL;
    }
    return sparse_layout(b->request, (const unsigned *)s->readback);
}
