/* Run the production Windows device binding, mapping and readback code.
   Simulate reversed enumeration and failures on the second allocation. */
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <assert.h>
#define CAP ((size_t)768 << 20)
#define CUDA(x) assert((x) == 0)
typedef int CUdevice, CUcontext, CUresult, CUmemGenericAllocationHandle;
typedef unsigned long long U64;
typedef struct { char bytes[16]; } CUuuid;
typedef struct { int id; } Location;
typedef struct { Location location; } CUmemAllocationProp;
typedef struct { Location location; int flags; } CUmemAccessDesc;
static const CUmemAllocationProp prop;
enum { CUDA_SUCCESS, CU_MEM_ACCESS_FLAGS_PROT_READ, CU_MEM_ACCESS_FLAGS_PROT_READWRITE };
typedef struct {
    size_t request, span, ptr;
    CUdevice device;
    CUcontext origin;
    U64 peer_read, peer_write;
    unsigned char *snapshot;
} Block;
static unsigned char images[2][16], gpu[2][16];
static Block blocks[] = {{16,16,0,1,2,1,0,images[0]}, {16,16,1,0,1,0,2,images[1]}};
static size_t count=2, charge=32, copied_bytes;
static int current, mapped[2], full, altered, peer, uploads, corrupt;
static int real_DeviceGetUuid(CUuuid *id,int d) {
    memset(id,0,sizeof *id);
    id->bytes[15] = (char)(2-d+(altered && d==0));
    return 0;
}
#include "../experiment/gpu_identity.h"
static void fault(const char *s,int code) { (void)s;(void)code;abort(); }
static int real_CtxPushCurrent(int c) { assert(!current);current=c;return 0; }
static int real_CtxGetDevice(int *d) { *d=current-1;return 0; }
static int real_CtxPopCurrent(int *c) { assert(current);*c=current;current=0;return 0; }
static int real_MemCreate(int *h,size_t n,const CUmemAllocationProp *p,int f) {
    assert(n==16 && !f && p->location.id==current-1);*h=current;return current==1 && full;
}
static int real_MemMap(size_t ptr,size_t n,int offset,int h,int flags) {
    assert(n==16 && !offset && h==current && !flags && blocks[ptr].origin==current);
    assert(!mapped[ptr]);mapped[ptr]=1;return 0;
}
static int real_MemRelease(int h) { assert(h==current);return 0; }
static int real_MemUnmap(size_t ptr,size_t n) { assert(n==16 && mapped[ptr]);mapped[ptr]=0;return 0; }
static int real_MemSetAccess(size_t ptr,size_t n,CUmemAccessDesc *a,size_t len) {
    assert(n==16 && len==2 && a[0].location.id==blocks[ptr].device);
    assert(a[1].location.id==1-a[0].location.id && a[1].flags==(ptr?2:1));
    return peer && ptr==1;
}
#include "../experiment/group_map.h"
static void unmap_checked(Block *b) { CUDA(real_MemUnmap(b->ptr,b->span)); }
static int real_MemcpyDtoH(void *dst,size_t ptr,size_t n) {
    assert(current==blocks[ptr].origin && n==16);memcpy(dst,gpu[ptr],n);return 0;
}
static int real_MemcpyHtoD(size_t ptr,void *src,size_t n) {
    assert(mapped[0] && mapped[1] && current==blocks[ptr].origin);
    memcpy(gpu[ptr],src,n);if (corrupt && ptr) gpu[ptr][5]++;uploads++;return 0;
}
static int real_CtxSynchronize(void) { assert(current);return 0; }
static void protect_range(size_t first,size_t end) { assert(first+1==end && current==blocks[first].origin); }
#include "../experiment/group_memory.h"
int main(void) {
    const char *ids = "GPU-00000000-0000-0000-0000-000000000002,GPU-00000000-0000-0000-0000-000000000001";
    assert(!gpu_plan(ids,"256,256"));
    assert(gpu_plan(ids,"256,512"));
    device_charge[0]=device_charge[1]=16;
    assert(remaining(0)==(256u<<20)-16 && remaining(1)==(512u<<20)-16);
    memset(gpu[0],7,16);memset(gpu[1],9,16);
    save_group();
    assert(copied_bytes==32 && !current);
    memset(gpu,0,sizeof gpu);
    full=1;
    assert(!restore_group() && !mapped[0] && !mapped[1] && !current && !uploads);
    full=0;altered=1;
    assert(!restore_group() && !mapped[0] && !mapped[1] && !current && !uploads);
    altered=0;peer=1;
    assert(!restore_group() && !mapped[0] && !mapped[1] && !current && !uploads);
    peer=0;
    corrupt=1;
    assert(!restore_group() && !current && !mapped[0] && !mapped[1] && uploads==2);
    corrupt=0;
    assert(restore_group() && !current && uploads==4);
    assert(gpu[0][15]==7 && gpu[1][15]==9);
}
