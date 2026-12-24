/* Grid x selects a complete 2 MiB tile. Grid y divides its 512 rows
 * between CTAs. Each lane may stop at its first nonzero vector, but all
 * lanes vote. Only unanimous slices publish their own one-based index.
 * A partial tail is always copied. */
#pragma once
_Static_assert(TILE_BYTES == 2097152 && sizeof(unsigned) == 4, "automatic scan ABI");
static const char auto_zero_ptx[] =
".version 7.0\n.target sm_70\n.address_size 64\n"
".visible .entry vrs_zero(.param .u64 data, .param .u64 output) {\n"
".reg .pred p,f; .reg .b32 tid,bid,i,x,y,z,w,slices,step,part;\n"
".reg .b64 base,q,out;\n"
"ld.param.u64 base,[data]; ld.param.u64 out,[output];\n"
"mov.u32 tid,%tid.x; mov.u32 bid,%ctaid.x;\n"
"mad.wide.u32 base,bid,2097152,base; shl.b32 i,tid,4;\n"
"mov.u32 slices,%nctaid.y; mov.u32 part,%ctaid.y;\n"
"mad.lo.u32 i,part,4096,i; shl.b32 step,slices,12;\n"
"mad.lo.u32 bid,bid,slices,part;\n"
"L: cvt.u64.u32 q,i; add.u64 q,base,q;\n"
"ld.global.cg.v4.u32 {x,y,z,w},[q];\n"
"or.b32 x,x,y; or.b32 z,z,w; or.b32 x,x,z;\n"
"setp.ne.u32 f,x,0; @f bra VOTE;\n"
"add.u32 i,i,step; setp.lt.u32 p,i,2097152; @p bra L;\n"
"VOTE: bar.red.or.pred p,0,f; @p ret;\n"
"setp.ne.u32 p,tid,0; @p ret;\n"
"mad.wide.u32 out,bid,4,out; add.u32 x,bid,1; st.global.u32 [out],x; ret;\n"
"}\n"
/* Independent restore check. Each CTA ORs all bits of a contiguous
 * 64 KiB segment, including all 16 rows, before publishing a tag. */
".visible .entry vrs_filled(.param .u64 data, .param .u64 output, .param .u32 first) {\n"
".reg .pred p,f; .reg .b32 tid,bid,i,x,y,z,w,acc,offset;\n"
".reg .b64 base,q,out;\n"
"ld.param.u64 base,[data]; ld.param.u64 out,[output]; ld.param.u32 offset,[first];\n"
"mov.u32 tid,%tid.x; mov.u32 bid,%ctaid.x; mov.u32 acc,0;\n"
"mad.wide.u32 base,bid,65536,base; shl.b32 i,tid,4;\n"
"R: cvt.u64.u32 q,i; add.u64 q,base,q;\n"
"ld.global.cg.v4.u32 {x,y,z,w},[q];\n"
"or.b32 acc,acc,x; or.b32 acc,acc,y; or.b32 acc,acc,z; or.b32 acc,acc,w;\n"
"add.u32 i,i,4096; setp.lt.u32 p,i,65536; @p bra R;\n"
"setp.ne.u32 f,acc,0; bar.red.or.pred p,0,f; @p ret;\n"
"setp.ne.u32 p,tid,0; @p ret;\n"
"add.u32 i,bid,offset; mad.wide.u32 out,i,4,out; add.u32 x,i,1; st.global.u32 [out],x; ret;\n"
"}\n";

#include "auto_fill.h"
static CUfunction fill_check;

typedef CUresult (CUDAAPI *DevicePointer)(CUdeviceptr *, void *, unsigned);
static CUdeviceptr vote_address(HMODULE lib, TransferSlot *s) {
    DevicePointer address = (DevicePointer)(void *)GetProcAddress(lib, "cuMemHostGetDevicePointer_v2");
    CUdeviceptr dst;
    if (!address || address(&dst, s->readback, 0)) return 0;
    return dst;
}

/* Called only after map_all succeeded and before starting the copy lanes.
 * Do not skip a single tile unless the entire pass has completed. */
static int prefill_zeros(size_t first, size_t end) {
    if (!fill_check || pool.chunk != TILE_BYTES || first >= end ||
        !worth_prefill(blocks + first, end - first)) return 0;
    TransferSlot *slot = &pool.slots[0];
    CUdeviceptr tags = 0;
    for (size_t i = first; i < end; ++i) {
        const Block *b = blocks + i;
        if (!b->sparse) continue;
        if (slot->size || b->direct || b->remote || b->ptr % 16) return 0;
        if (!tags) tags = vote_address(GetModuleHandleW(L"nvcuda.dll"), slot);
        if (!tags || !fill_sparse_runs(b, slot, tags, fill_check)) return 0;
    }
    return tags != 0;
}

/* Only while drained, with the owning context current. Borrow the idle
 * readback buffer until the stream fence. No extra GPU scratch allocation
 * and no assumption that host and device pointers have equal values. */
static size_t *measure_layout(const Block *b) {
    static CUfunction fn;
    static int unavailable;
    size_t tiles = b->request / TILE_BYTES;
    unsigned slices = scan_slices(tiles);
    if (unavailable || b->direct || tiles < 8 || b->ptr % 16 ||
        tiles > TILE_BYTES / sizeof(unsigned) / slices || !pool_init() ||
        pool.chunk != TILE_BYTES) return NULL;
    TransferSlot *s = &pool.slots[0];
    if (s->size) fault("scan-slot", -1);
    HMODULE lib = GetModuleHandleW(L"nvcuda.dll");
    CUdeviceptr dst = vote_address(lib, s);
    if (!dst) {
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
        if (get(&kernel, mod, "vrs_filled") == CUDA_SUCCESS) fill_check = kernel;
        unavailable = 0;
    }
    memset(s->readback, 0, tiles * slices * sizeof(unsigned));
    void *args[] = { (void *)&b->ptr, &dst };
    CUresult rc = real_LaunchKernel(fn, (unsigned)tiles, slices, 1, 256, 1, 1, 0, s->stream, args, NULL);
    CUDA(real_StreamSynchronize(s->stream));
    if (rc != CUDA_SUCCESS) {
        unavailable = 1;
        return NULL;
    }
    return sparse_layout(b->request, (const unsigned *)s->readback, slices);
}
