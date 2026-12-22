/* Exercise the native RAM mapping and split-allocation error paths on CPU. */
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include "../experiment/eligible.h"
#define MAX_BLOCKS 8
#define CAP (2*gran)
#define TILE_BYTES (2u << 20)
#define CUDA(x) assert((x) == 0)
enum { CUDA_SUCCESS, CUDA_ERROR_OUT_OF_MEMORY, CU_MEM_ALLOCATION_TYPE_PINNED,
       CU_MEM_LOCATION_TYPE_HOST_NUMA, CU_MEM_ACCESS_FLAGS_PROT_READWRITE,
       CU_MEM_ALLOC_GRANULARITY_MINIMUM };
typedef uint64_t U64, CUdeviceptr, CUmemGenericAllocationHandle;
typedef int CUdevice, CUresult, CUcontext;
typedef struct { int type, id; } CUmemLocation;
typedef struct { int type; CUmemLocation location; } CUmemAllocationProp;
typedef struct { CUmemLocation location; unsigned flags; } CUmemAccessDesc;
typedef struct {
    CUdeviceptr allocation, ptr;
    CUcontext origin;
    CUdevice device;
    size_t span, request, accessed;
    unsigned char *snapshot;
    U64 host_handle, peer_read, peer_write;
    int pinned, direct, valid, remote, candidate, previous_light, remote_age;
} Block;
static const CUmemAllocationProp prop = {.location={1,0}};
static Block blocks[MAX_BLOCKS];
static int gpu_count=1, incompatible, captures, graphs, context=3, heap;
static size_t gran=TILE_BYTES, count, device_charge[1], charge, bytes;
static size_t pinned_bytes, cold_bytes, pin_limit=8*TILE_BYTES;
static struct { int chunk; } pool;
static int failure, maps, handles, reservations, snapshots;
static void AcquireSRWLockExclusive(int *lock) { assert(!(*lock)++); }
static void ReleaseSRWLockExclusive(int *lock) { assert(!--*lock); }
static void fault(const char *why,int code) { (void)why;(void)code;abort(); }
static size_t remaining(int d) { return 2*gran - device_charge[d]; }
static void pool_destroy(void) { pool.chunk=0; }
static int make_snapshot(Block *b) {
    assert(b->span); if (failure==7) return 7;
    snapshots++;return 0;
}
static void drop_snapshot(Block *b) { assert(b->span && snapshots--); }
static int map_block(Block *b) {
    assert(b->ptr); if (failure==8) return 8;
    maps++; return 0;
}
static int real_MemGetAllocationGranularity(size_t *unit,const CUmemAllocationProp *p,int type) {
    assert(p && type==CU_MEM_ALLOC_GRANULARITY_MINIMUM); *unit=gran;return failure==1;
}
static int real_MemAddressReserve(U64 *addr,size_t n,size_t align,U64 x,U64 y) {
    assert(n && !align && !x && !y);
    if (failure==2) return 2;
    *addr=gran*16; reservations++; return 0;
}
static int real_MemAddressFree(U64 addr,size_t n) {assert(addr && n && reservations--);return 0;}
static int real_MemCreate(U64 *h,size_t n,const CUmemAllocationProp *p,U64 flags) {
    assert(n && p && !flags); if (failure==3) return 3;
    *h=42;handles++;return 0;
}
static int real_MemRelease(U64 h) {assert(h && handles--);return 0;}
static int real_MemMap(U64 a,size_t n,size_t off,U64 h,U64 flags) {
    assert(a && n && !off && h && !flags);if(failure==4) return 4;
    maps++;return 0;
}
static int real_MemUnmap(U64 a,size_t n) {assert(a && n && maps--);return 0;}
static int real_MemSetAccess(U64 a,size_t n,CUmemAccessDesc *d,size_t len) {
    assert(a && n && d && len==1);return failure==5;
}
static int real_MemGetAccess(U64 *f,CUmemLocation *l,U64 a) {
    assert(l && a); *f=failure==6 ? 0 : CU_MEM_ACCESS_FLAGS_PROT_READWRITE;return 0;
}
static int real_CtxSynchronize(void) {return 0;}
#include "../experiment/remote.h"
#include "../experiment/host_extension.h"

static void empty(void) {
    assert(!count && !charge && !device_charge[0] && !bytes && !host_used && !extension_count);
    assert(!maps && !handles && !reservations && !snapshots && !remote_reserved && !pinned_bytes);
}
int main(void) {
    host_limit = gran;
    remote_mode = 1;
    U64 ptr=0;
    for (failure=1; failure<=8; ++failure) {
        assert(extend_allocation(&ptr, 3*gran, device_prefix(0, 3*gran), context, 0)!=0 && !ptr);
        empty();
    }
    failure=0;
    assert(extend_allocation(&ptr, 4*gran, device_prefix(0, 4*gran), context, 0)!=0);
    empty();
    assert(!extend_allocation(&ptr, 3*gran, device_prefix(0, 3*gran), context, 0));
    assert(!extension_room() && charge==2*gran && host_used==gran);
    assert(extension_index(ptr)==0 && extension_index(ptr+gran)==extension_count);
    free_extension(0);
    empty();
    Block *b = blocks;
    *b=(Block){.origin=context,.ptr=gran,.request=gran,.span=gran,.valid=1};
    for (failure=1;failure<=6;++failure) {
        assert(!remote_snapshot(b));
        empty();
    }
    failure=0;
    b->direct=1;
    assert(!remote_snapshot(b));
    b->direct=0;
    assert(remote_snapshot(b));
    count=1;
    for (int it=0; it<2; ++it) {
        remote_access(gran+16,gran/8);
        remote_drain();
        assert(b->candidate==it);
    }
    failure=5;
    assert(!remote_restore(b) && !b->candidate && maps==1);
    failure=0;
    for (int it=0; it<2; ++it) {
        remote_access(gran,1);
        remote_drain();
    }
    assert(remote_restore(b) && remote_bytes()==gran);
    remote_access(gran,gran/8);
    remote_access(gran,1);
    remote_drain();
    assert(!b->candidate);
    CUDA(real_MemUnmap(b->ptr,gran));
    b->remote=0;
    remote_access(gran,SIZE_MAX);
    remote_access(gran,1);
    assert(b->accessed==gran);
    remote_drain();
    assert(!b->candidate);
    remote_access(gran,1);
    remote_drain();
    remote_opaque=1;
    remote_access(gran,1);
    remote_drain();
    assert(!b->candidate && !b->previous_light);
    count=0;
    remote_drop(b);
    empty();
    return 0;
}
