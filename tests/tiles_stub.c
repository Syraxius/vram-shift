/* Same CPU plan, rollback and verification routines as the live worker.
 * A deterministic fake scan isolates table lifetimes from GPU execution. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include <setjmp.h>
typedef uintptr_t CUdeviceptr;
typedef uint64_t U64;
typedef void *CUcontext, *CUmodule, *CUstream, *CUfunction;
typedef int (*PFN_cuModuleLoadData)(void**, const char*);
typedef int (*PFN_cuModuleGetFunction)(void**, void*, const char*);
typedef struct {
    CUdeviceptr ptr;
    size_t request, span;
    int valid, skip;
    unsigned char *snapshot, *actions;
    void *tags;
} Block;
static Block blocks[5];
static size_t count, chunk_bytes;
static int adaptive=1, fast_save=1, double_buffer;
static unsigned fences;
static CUcontext context;
static struct { struct { CUstream stream; } slots[1]; } pool;
static jmp_buf failed;
#define CUDA(stmt) assert(!(stmt))
#define CUDA_SUCCESS 0
static void fault(const char *msg, int code) {
    assert(!strcmp(msg,"restore-fingerprint") && code==-1);
    longjmp(failed, 1);
}
static void *entry(const char *name, int v) { (void)name;(void)v; abort(); }
static int real_MemAlloc(CUdeviceptr *p, size_t n) { (void)p; (void)n; abort(); }
static int pool_init(void) {return 1;}
static int real_StreamSynchronize(CUstream s) { (void)s;fences++;return 0; }
static int real_MemcpyDtoH(void *p, CUdeviceptr r, size_t n) {
    memcpy(p,(void *)r,n);
    return 0;
}
static int emulate_scan(void **args);
#define real_LaunchKernel(a,b,c,d,e,f,g,h,i,j,k) ((void)(i),emulate_scan(j))
#include "../experiment/tiles.h"
#include "scan_reference.h"
static int emulate_scan(void **args) {
    unsigned char *data = (void *)*(CUdeviceptr *)args[0];
    size_t n = *(size_t *)args[1];
    Tag *out = (void *)*(CUdeviceptr *)args[2];
    for (size_t i = 0; i < n; i += SCAN_UNIT)
        out[i/SCAN_UNIT] = reference_stripe(data+i, n-i > SCAN_UNIT ? SCAN_UNIT : n-i);
    return 0;
}

static size_t unmapped, prepared;
static int no_room;
static int real_CtxSynchronize(void) {return 0;}
static int real_CtxPushCurrent(CUcontext c) { (void)c; return 0; }
static int real_CtxPopCurrent(CUcontext *c) { *c = NULL; return 0; }
static void save_range(size_t i,size_t j) { assert(i<=j); prepared=j; }
static void unmap_checked(Block *b) { unmapped+=b->span; }
static int map_range(size_t begin, size_t end) {assert(begin<end && end==preloaded); return !no_room;}
static void parallel_copy(int saving) {assert(!saving && restoring_first < restoring_end && restoring_end==preloaded);}
#include "../experiment/duplex.h"

/* Two adjacent words trade sign bits. The legacy checks and the plain
 * sum all agree. Only the high half of the weighted sum distinguishes
 * this pair. Both reuse and post-upload verification must reject it. */
static void adjacent_word_regression(void) {
    unsigned char data[SCAN_UNIT] = {0};
    Block b = {.ptr = (uintptr_t)data, .request = sizeof data};
    data[64519] = 0x80;
    assert(plan_save(&b) == SCAN_UNIT);
    b.valid = 1;
    Tag initial = *(Tag *)b.tags;
    assert(plan_save(&b) == 0);
    data[64519] = 0;
    data[64523] = 0x80;
    Tag changed = reference_stripe(data, sizeof data);
    assert(initial.a == changed.a && initial.b == changed.b && initial.any == changed.any);
    assert(initial.sum_lo == changed.sum_lo && initial.sum_hi == changed.sum_hi);
    assert(initial.weighted_lo == changed.weighted_lo && initial.weighted_hi != changed.weighted_hi);
    blocks[0] = b;
    if (!setjmp(failed)) { check_tags(0,1); abort(); }
    assert(plan_save(&b) == SCAN_UNIT);
    check_tags(0,1);
    forget_tiles(&b);
    blocks[0] = (Block){0};
}

int main(void) {
    tile_options();
    assert(!saving_first && !saving_end);
    const size_t n=2*TILE_BYTES+SCAN_UNIT+3;
    scan_fn = &pool;
    scan_result = (uintptr_t)calloc(2*tag_count(n),sizeof(Tag));
    scratch_tags = malloc(2*tag_count(n)*sizeof(Tag));
    skip_zero=delta_tiles=gpu_check=1;
    adjacent_word_regression();
    stats = (TileStats){0};
    unsigned char *data = calloc(n,1);
    Block *b=blocks;
    b->request=n;
    b->ptr=(uintptr_t)data;
    b->snapshot=malloc(n);
    memset(b->snapshot,42,n);
    data[n-1]=7;
    data[0]=1;
    assert(plan_save(b)==n-TILE_BYTES);
    assert(zero_fill(b,TILE_BYTES) && !zero_fill(b,n-1));
    assert(b->snapshot[TILE_BYTES]==0 && b->snapshot[2*TILE_BYTES-1]==0);
    stats = (TileStats){0};
    b->skip=1;
    assert(!plan_save(b) && stats.filled==TILE_BYTES);
    b->skip=0;
    b->valid=1;
    memcpy(b->snapshot,data,n);
    assert(plan_save(b)==0);
    data[n-1]=8;
    assert(plan_save(b)==SCAN_UNIT+3);
    double_buffer=1;
    blocks[1]=*b;
    fences=0;
    check_tags(0,2);
    assert(fences==1 && stats.checked==2*n);
    data[n-1]=9;
    if (!setjmp(failed)) {check_tags(0,1);abort();}
    b->valid=0;
    assert(plan_save(b)==n-TILE_BYTES);
    b->valid=1;
    delta_tiles=0;
    assert(plan_save(b)==n-TILE_BYTES);
    forget_tiles(b);
    assert(!b->tags && !b->actions);
    assert(plan_save(b)==n-TILE_BYTES);
    forget_tiles(b);
    free(data); free(b->snapshot); free(scratch_tags); free((void *)scan_result);

    for (count=0;count<5;count++) blocks[count]=(Block){.request=7,.span=8};
    assert(spill_prefix()==16 && unmapped==16 && spilled==prepared && prepared==2);
    no_room=1;
    assert(!preload_prefix(16) && !preloaded);
    no_room=0;
    assert(preload_prefix(15)==8 && preloaded==1 && stats.early==7);
    cancel_preload();
    assert(!preloaded && !stats.early && !stats.checked && unmapped==24);
    assert(!preload_prefix(7));
    issued_bytes=0; spilled=0; unmapped=0;
    assert(spill_window(8)==8 && spill_window(24)==24 && unmapped==24);
    assert(preload_prefix(8)==8 && preload_prefix(16)==16 && stats.early==14);
    no_room=1;
    assert(!preload_prefix(32) && !preloaded && !stats.early);
    return 0;
}
