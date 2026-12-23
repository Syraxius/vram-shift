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
    int valid, skip, pinned;
    U64 *disk;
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

static size_t plan_one(Block *b) {
    size_t tags = save_tags(b);
    if (tags) {
        enqueue_scan(b, 0);
        collect_scans(tags);
    }
    return plan_save(b, tags ? scratch_tags : NULL);
}

/* Batch two differently sized mappings around a protected mapping, then
   exhaust the scratch space exactly. The partial final stripe must survive. */
static void save_batch_regression(void) {
    unsigned char *a = calloc(1, SCAN_UNIT), *b = calloc(1, SCAN_UNIT + 3);
    a[5] = 19;
    b[SCAN_UNIT + 2] = 45;
    blocks[0] = (Block){.request=SCAN_UNIT,.ptr=(uintptr_t)a};
    blocks[1] = (Block){.request=SCAN_UNIT,.skip=1};
    blocks[2] = (Block){.request=7};
    blocks[3] = (Block){.request=SCAN_UNIT+3,.ptr=(uintptr_t)b};
    blocks[4] = blocks[0];
    size_t used = 0;
    fences = 0;
    assert(scan_batch(0,5,3,&used)==4 && used==3 && fences==1);
    assert(plan_save(&blocks[0],scratch_tags)==SCAN_UNIT);
    assert(!plan_save(&blocks[1],NULL));
    assert(plan_save(&blocks[2],NULL)==7);
    assert(plan_save(&blocks[3],scratch_tags+1)==SCAN_UNIT+3);
    Tag last = reference_stripe(b+SCAN_UNIT,3);
    assert(!memcmp((Tag *)blocks[3].tags+1,&last,sizeof last));
    assert(scan_batch(4,5,3,&used)==5 && used==1 && fences==2);
    assert(scan_batch(3,5,1,&used)==4 && !used && fences==2);
    assert(scan_batch(1,3,1,&used)==3 && !used && fences==2);
    batch_tiles=0;
    assert(scan_batch(0,5,3,&used)==1 && used==1 && fences==3);
    batch_tiles=1;
    fast_save=0;
    assert(scan_batch(0,5,3,&used)==5 && !used && fences==3);
    fast_save=1;
    for (int i=0;i<5;i++) forget_tiles(&blocks[i]);
    memset(blocks,0,sizeof blocks);
    free(a);
    free(b);
}

/* Two adjacent words trade sign bits. The legacy checks and the plain
 * sum all agree. Only the high half of the weighted sum distinguishes
 * this pair. Both reuse and post-upload verification must reject it. */
static void adjacent_word_regression(void) {
    unsigned char data[SCAN_UNIT] = {0};
    Block b = {.ptr = (uintptr_t)data, .request = sizeof data};
    data[64519] = 0x80;
    assert(plan_one(&b) == SCAN_UNIT);
    b.valid = 1;
    Tag initial = *(Tag *)b.tags;
    assert(plan_one(&b) == 0);
    data[64519] = 0;
    data[64523] = 0x80;
    Tag changed = reference_stripe(data, sizeof data);
    assert(initial.a == changed.a && initial.b == changed.b && initial.any == changed.any);
    assert(initial.sum_lo == changed.sum_lo && initial.sum_hi == changed.sum_hi);
    assert(initial.weighted_lo == changed.weighted_lo && initial.weighted_hi != changed.weighted_hi);
    blocks[0] = b;
    if (!setjmp(failed)) { check_tags(0,1); abort(); }
    assert(plan_one(&b) == SCAN_UNIT);
    check_tags(0,1);
    forget_tiles(&b);
    blocks[0] = (Block){0};
}

static void direct_run_regression(void) {
    unsigned char a[11] = {0};
    const size_t t = TILE_BYTES;
    Block b = {.request=10*t+31, .pinned=1, .actions=a, .tags=a};
    batch_tiles=0;
    assert(direct_run(&b,0,t,1)==t && direct_run(&b,0,t,0)==t);
    batch_tiles=1;
    assert(direct_run(&b,0,t,1)==8*t);
    assert(direct_run(&b,8*t,t,0)==2*t+31);
    assert(direct_run(&b,10*t,t,1)==31);
    a[2]=2; a[4]=a[5]=1;
    assert(direct_run(&b,0,t,0)==2*t);
    assert(direct_run(&b,0,t,1)==4*t);
    assert(direct_run(&b,4*t,t,1)==2*t);
    b.tags=NULL;
    assert(direct_run(&b,0,t,1)==t);
    b.tags=a;
    gpu_check=0;
    assert(direct_run(&b,0,t,1)==t);
    gpu_check=1;
    inspect_tiles=1;
    assert(direct_run(&b,0,t,0)==t);
    inspect_tiles=0;
    U64 disk=0;
    b.disk=&disk;
    assert(direct_run(&b,0,t,1)==t);
    b.disk=NULL;
    b.pinned=0;
    assert(direct_run(&b,0,t,1)==t && direct_run(&b,0,t,0)==t);

    /* Exhaust every sequence of five copy, fill or reuse decisions, with
       and without a partial last tile. Each lane uses this same partition. */
    b.pinned=1;
    for (unsigned pattern=0; pattern<243; ++pattern) {
        unsigned x=pattern;
        for (unsigned i=0;i<5;++i,x/=3) a[i]=x%3;
        for (unsigned tail=0;tail<2;++tail) {
            b.request=tail ? 4*t+11 : 5*t;
            for (int restore=0;restore<2;++restore) {
                size_t off=0;
                while (off<b.request) {
                    unsigned action=a[off/t];
                    size_t n=(!restore && action) ? (b.request-off<t ? b.request-off : t)
                                                   : direct_run(&b,off,t,restore);
                    assert(n && n<=8*t && off+n<=b.request);
                    for (size_t j=off; j<off+n; j+=t)
                        assert(restore ? (a[j/t]==1)==(action==1) : a[j/t]==action);
                    off+=n;
                    assert(off==b.request || off%t==0);
                }
            }
        }
    }
}

int main(void) {
    assert(!setenv("NVSB_TILES", "512", 1));
    tile_options();
    assert(compact_pages && !double_buffer && !gpu_check && !skip_zero && !delta_tiles);
    assert(!setenv("NVSB_TILES", "0", 1));
    tile_options();
    assert(!compact_pages);
    assert(!saving_first && !saving_end);
    const size_t n=2*TILE_BYTES+SCAN_UNIT+3;
    scan_fn = &pool;
    scan_result = (uintptr_t)calloc(2*tag_count(n),sizeof(Tag));
    scratch_tags = malloc(2*tag_count(n)*sizeof(Tag));
    skip_zero=delta_tiles=gpu_check=1;
    direct_run_regression();
    save_batch_regression();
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
    assert(plan_one(b)==n-TILE_BYTES);
    assert(zero_fill(b,TILE_BYTES) && !zero_fill(b,n-1));
    assert(b->snapshot[TILE_BYTES]==0 && b->snapshot[2*TILE_BYTES-1]==0);
    stats = (TileStats){0};
    b->skip=1;
    assert(!plan_one(b) && stats.filled==TILE_BYTES);
    b->skip=0;
    b->valid=1;
    memcpy(b->snapshot,data,n);
    assert(plan_one(b)==0);
    data[n-1]=8;
    assert(plan_one(b)==SCAN_UNIT+3);
    double_buffer=1;
    blocks[1]=*b;
    fences=0;
    check_tags(0,2);
    assert(fences==1 && stats.checked==2*n);
    data[n-1]=9;
    if (!setjmp(failed)) {check_tags(0,1);abort();}
    b->valid=0;
    assert(plan_one(b)==n-TILE_BYTES);
    b->valid=1;
    delta_tiles=0;
    assert(plan_one(b)==n-TILE_BYTES);
    forget_tiles(b);
    assert(!b->tags && !b->actions);
    assert(plan_one(b)==n-TILE_BYTES);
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
