/* Compile the real interposer into a CPU process. The fake device forgets
 * all bytes on unmap. Test cases choose a driver operation to fail. */
#undef NDEBUG
#include <assert.h>
#include "../experiment/slot.c"

#define BASE 65536
static const char *fault;
static int mapped;
static unsigned char backing[LIMIT];

static int status(const char *name) { return !strcmp(fault, name) ? 999 : 0; }
static int sync_device(void) { return status("sync"); }

static int granularity(size_t *n, const CUmemAllocationProp *p, int mode) {
    assert(p == &prop && mode == CU_MEM_ALLOC_GRANULARITY_MINIMUM);
    *n = 65536;
    return 0;
}
static int reserve(CUdeviceptr *ptr, size_t n, size_t align, CUdeviceptr hint, uint64_t flags) {
    assert(n == LIMIT && !align && !hint && !flags);
    *ptr = BASE;
    return 0;
}
static int release_va(CUdeviceptr ptr, size_t n) {
    assert(ptr == BASE && n == LIMIT && !mapped);
    return status("release_va");
}
static int create(CUmemGenericAllocationHandle *h, size_t n, const CUmemAllocationProp *p,
                  uint64_t flags) {
    assert(!mapped && n == LIMIT && p == &prop && !flags);
    *h = 1;
    return status("create");
}
static int release_handle(CUmemGenericAllocationHandle h) {
    assert(mapped && h == 1);
    return 0;
}
static int map_device(CUdeviceptr p, size_t n, size_t offset, CUmemGenericAllocationHandle h,
                      uint64_t flags) {
    assert(!mapped && p == BASE && n == LIMIT && !offset && h == 1 && !flags);
    mapped = 1;
    return status("map");
}
static int unmap_device(CUdeviceptr p, size_t n) {
    assert(mapped && p == BASE && n == LIMIT);
    memset(backing, 0, n);
    mapped = 0;
    return status("unmap");
}
static int grant_access(CUdeviceptr p, size_t n, const CUmemAccessDesc *desc, size_t count) {
    assert(mapped && p == BASE && n == LIMIT && count == 1);
    assert(desc->flags == CU_MEM_ACCESS_FLAGS_PROT_READWRITE);
    return status("access");
}
static int save_bytes(void *out, CUdeviceptr p, size_t n) {
    assert(mapped && p == BASE && n == LIMIT);
    memcpy(out, backing, n);
    return status("save");
}
static int restore_bytes(CUdeviceptr p, const void *in, size_t n) {
    assert(mapped && p == BASE && n == LIMIT);
    memcpy(backing, in, n);
    return status("restore");
}

int main(int argc, char **argv) {
    assert(argc == 2);
    fault = argv[1];
    driver = backing;  /* The test provides function pointers directly. */
    real_cuCtxSynchronize = sync_device;
    real_cuMemGetAllocationGranularity = granularity;
    real_cuMemAddressReserve = reserve;
    real_cuMemAddressFree = release_va;
    real_cuMemCreate = create;
    real_cuMemRelease = release_handle;
    real_cuMemMap = map_device;
    real_cuMemUnmap = unmap_device;
    real_cuMemSetAccess = grant_access;
    real_cuMemcpyDtoH_v2 = save_bytes;
    real_cuMemcpyHtoD_v2 = restore_bytes;

    CUdeviceptr p = 0;
    assert(cuMemAlloc_v2(&p, LIMIT) == CUDA_SUCCESS);
    assert(p == BASE && mapped && !remaining);
    memset(backing, 0x5b, LIMIT);
    assert(cuCtxSynchronize() == CUDA_SUCCESS);
    assert(p == BASE && mapped && !remaining);
    for (size_t i = 0; i < LIMIT; i++) assert(backing[i] == 0x5b);
    assert(cuMemFree_v2(p) == CUDA_SUCCESS);
    assert(!mapped && !host && !address && remaining == LIMIT);
    return 0;
}
