/* Use the Windows mapping tracker itself. Stand in for the CUDA and Win32 APIs. */
#include <stdlib.h>
#define CHECK(test) do { if (!(test)) abort(); } while (0)
#include <stdint.h>
#include <stddef.h>

#define CUDAAPI
#define MAX_BLOCKS 8
#define CAP 8192
enum { CUDA_SUCCESS = 0, CUDA_ERROR_OUT_OF_MEMORY = 2,
       CU_MEM_ACCESS_FLAGS_PROT_READ = 1, CU_MEM_LOCATION_TYPE_HOST_NUMA = 3, CU_MEM_ACCESS_FLAGS_PROT_READWRITE = 3 };
typedef uint64_t U64, CUdeviceptr, CUmemGenericAllocationHandle;
typedef void *CUcontext;
typedef int CUresult, CUdevice;
#define CU_MEM_ACCESS_FLAGS_PROT_NONE 0
typedef struct { int type, id; } Location;
typedef struct {
    int type, requestedHandleTypes, win32HandleMetaData;
    Location location;
    struct { int compressionType, gpuDirectRDMACapable, usage; } allocFlags;
} CUmemAllocationProp;
typedef struct { Location location; int flags; } CUmemAccessDesc;
typedef struct {
    CUdeviceptr ptr;
    CUcontext origin;
    CUdevice device;
    U64 peer_read,peer_write;
    size_t request, span;
    CUmemGenericAllocationHandle handle;
    int direct, released, accessible, readonly, valid, pinned, remote, candidate;
    void *tags;
    size_t cost, heat;
} Block;
static Block blocks[MAX_BLOCKS];
static size_t device_charge[2],count, charge, bytes, snapshots;
static int heap, incompatible, active, failure;
static CUcontext context = &heap;
static const CUmemAllocationProp prop = { .type = 1, .location = {1, 0} };
static void enter(void) { CHECK(!active++); }
static void leave(void) { CHECK(!--active); }
static void AcquireSRWLockExclusive(int *p) { CHECK(!(*p)++); }
static void ReleaseSRWLockExclusive(int *p) { CHECK(!--*p); }
static void hold_residency(const char *why) { CHECK(why); incompatible = 1; }
static size_t gpu_count=1;
static int allowed_device(int id) { return (size_t)id<gpu_count; }
static int real_CtxGetDevice(int *d) { *d=0;return 0; }
static size_t remaining(int id) { CHECK(allowed_device(id)); return CAP-charge; }
static int real_CtxGetCurrent(void **p) { *p = context; return 0; }
static void drop_snapshot(Block *b) { CHECK(b->span && snapshots--); }
static int make_snapshot(Block *b) { CHECK(b->span); snapshots++; return 0; }
static int real_MemCreate(U64 *h, size_t n, const CUmemAllocationProp *p, U64 f) {
    static U64 next;
    CHECK(p && n && !f);
    *h = ++next;
    return failure;
}
static int real_MemMap(U64 ptr, size_t n, size_t off, U64 h, U64 f) {
    CHECK(ptr && n && h && !off && !f);
    return failure;
}
static int real_MemRelease(U64 h) { CHECK(h); return failure; }
static int real_MemUnmap(U64 ptr, size_t n) { CHECK(ptr && n); return failure; }
static int real_MemSetAccess(U64 ptr, size_t n, const CUmemAccessDesc *a, size_t len) {
    CHECK(ptr && n && a && len);
    return failure;
}
static int real_MemRetainAllocationHandle(U64 *h, void *p) { CHECK(h && p); return failure; }

static int double_buffer, gpu_check;
#define TILE_BYTES 2048
static int zero_fill(const Block *b, size_t off) { return b->ptr == 2048 && !off; }
static int disk_source(const Block *b, size_t off) { (void)b; (void)off; return 0; }
#include "../experiment/app_vmm.h"

int main(void) {
    double_buffer=1;
    blocks[0]=(Block){.request=2048,.span=2048,.ptr=2048};
    blocks[1]=(Block){.request=2048,.span=2048,.ptr=4096};
    count=2;
    retain_backing(2048);
    CHECK(count==1 && blocks[1].ptr==4096 && held==1);
    join_backing();
    blocks[0].ptr=8192;
    blocks[0].heat=512;
    retain_backing(2048);
    CHECK(count==1 && blocks[1].ptr==8192 && held==1);
    join_backing(); count=0; double_buffer=0;
    for (unsigned i = 0; i < 8; ++i)
        CHECK(reusable[i] == ((i & 1) && (i & 6)));
    CUmemAccessDesc access = {{1, 0}, 3};
    U64 a, b;
    size_t num, saved, span;
    failure = CUDA_ERROR_OUT_OF_MEMORY;
    CHECK(track_MemCreate(&a, 1024, &prop, 0) == failure && !charge && !count && !snapshots);
    failure = 0;
    CHECK(!track_MemCreate(&a, 1024, &prop, 0) && incomplete_mapping());
    CHECK(!track_MemMap(1024, 1024, 0, a, 0) && incomplete_mapping());
    CHECK(!track_MemSetAccess(1024, 1024, &access, 1) && !incomplete_mapping());
    CHECK(!track_MemCreate(&b, 2048, &prop, 0));
    CHECK(!track_MemMap(2048, 2048, 0, b, 0));
    CHECK(!track_MemRelease(b) && incomplete_mapping());
    CHECK(!track_MemSetAccess(2048, 2048, &access, 1) && !incomplete_mapping());
    gpu_count=2;
    CUmemAccessDesc access_list[] = {access, {{1,1},CU_MEM_ACCESS_FLAGS_PROT_READWRITE}};
    CHECK(!track_MemSetAccess(2048,2048,access_list,2));
    CHECK(!incompatible && blocks[1].peer_write==2 && blocks[1].device==0);
    access_list[1].flags=CU_MEM_ACCESS_FLAGS_PROT_READ;
    CHECK(!track_MemSetAccess(2048,2048,&access_list[1],1));
    CHECK(blocks[1].peer_read==2 && !blocks[1].peer_write);
    access_list[1].flags=CU_MEM_ACCESS_FLAGS_PROT_NONE;
    CHECK(!track_MemSetAccess(2048,2048,&access_list[1],1));
    CHECK(!blocks[1].peer_read && !blocks[1].peer_write && !incomplete_mapping());
    gpu_count=1;
    for (int i = 0; i < 100; i++) {
        split_backing();
        CHECK(count == 1 && blocks[0].ptr == 2048 && held == 1 && charge == 3072);
        reclaimable(&num, &saved, &span);
        CHECK(num == 1 && saved == 2048 && span == 2048);
        retain_backing(2047);
        CHECK(count == 1);
        retain_backing(2048);
        CHECK(!count && held == 2 && charge == 3072);
        join_backing();
        CHECK(count == 2 && !held && by_handle(a)->ptr == 1024);
    }
    CUmemAccessDesc ro = access;
    ro.flags = CU_MEM_ACCESS_FLAGS_PROT_READ;
    blocks[0].valid = 1;
    CHECK(!track_MemSetAccess(blocks[0].ptr, blocks[0].span, &ro, 1));
    CHECK(blocks[0].readonly && !blocks[0].valid);
    CHECK(!track_MemSetAccess(blocks[0].ptr, blocks[0].span, &access, 1) && !blocks[0].readonly);
    CHECK(track_MemCreate(&b, 6144, &prop, 0) == CUDA_ERROR_OUT_OF_MEMORY);
    failure = 1;
    CHECK(track_MemUnmap(1024, 3072) && count == 2 && snapshots == 2);
    failure = 0;
    CHECK(!track_MemUnmap(1024, 3072) && incomplete_mapping());
    CHECK(count == 1 && charge == 1024 && !by_handle(a)->ptr);
    CHECK(!track_MemRelease(a) && !charge && !count && !snapshots);
    CUmemAllocationProp cpu = prop;
    cpu.location.type = CU_MEM_LOCATION_TYPE_HOST_NUMA;
    CHECK(!track_MemCreate(&a, 65536, &cpu, 0) && !charge && !count && host_count == 1);
    CHECK(!track_MemMap(8192, 65536, 0, a, 0));
    CHECK(!track_MemSetAccess(8192, 65536, &access, 1));
    CHECK(!track_MemRelease(a) && !track_MemUnmap(8192, 65536));
    CHECK(!host_count && !incompatible && !active && !heap);
    CHECK(!track_MemCreate(&a, 1024, &prop, 0));
    CHECK(!track_MemMap(1024, 1024, 0, a, 0));
    CHECK(!track_MemMap(2048, 1024, 0, a, 0) && incompatible);
    incompatible = 0;
    CHECK(!track_MemRetainAllocationHandle(&a, &heap) && incompatible);
    return 0;
}
