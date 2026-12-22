/* Run the actual layer admission function with deliberately missing,
 * unverified, repeated, retained and wrong-context dependencies. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include "../experiment/eligible.h"
#define CUDAAPI
#define __declspec(x)
#define CU_STREAM_LEGACY ((CUstream)1)
#define CU_STREAM_PER_THREAD ((CUstream)2)
static int output;
enum { CUDA_SUCCESS, CUDA_ERROR_NOT_INITIALIZED, CUDA_ERROR_INVALID_VALUE, CUDA_ERROR_INVALID_CONTEXT, INFINITE };
typedef uint64_t CUdeviceptr;
typedef void *CUfunction, *CUstream, *CUcontext;
typedef int CUresult;
typedef struct { CUdeviceptr ptr; } Block;
static Block blocks[4] = {{1},{2},{3},{4}};
static size_t count = 3, held = 1;
static int requested, gate, changed, running, incompatible, early, ordinary;
static CUcontext context = &gate, current = &gate;
#define TRANSFER_SLOTS 4
static void AcquireSRWLockExclusive(int *p) { assert(!(*p)++); }
static void ReleaseSRWLockExclusive(int *p) { assert((*p)-- == 1); }
static void send_line(const char *s) { assert(!strcmp(s,"need\n")); }
static void fault(const char *s, int e) { (void)s; (void)e; abort(); }
static int GetLastError(void) { return 0; }
static void WakeAllConditionVariable(int *cv) { ++*cv; }
static int SleepConditionVariableSRW(int *cv,int *lock,int t,int flags) {
    assert(cv==&changed && *lock && t==INFINITE && !flags);
    running=1; /* simulate the normal reopen */
    return 1;
}
static int real_CtxGetCurrent(CUcontext *ctx) { *ctx=current; return 0; }
static void admit_call(int write) { assert(write); ReleaseSRWLockExclusive(&gate); ++early; }
static void leave(void) { assert(!gate); }
static size_t checked, protected;
static void pipeline_range(int lanes, size_t start, size_t end) {
    assert(!gate && lanes==4 && checked==start && start<end && end<=count);
    checked=end;
}
static void protect_range(size_t start, size_t end) {
    assert(!gate && checked==end && protected==start);
    protected=end;
}
static int launch(CUfunction f,unsigned a,unsigned b,unsigned c,unsigned x,unsigned y,
                  unsigned z,unsigned sh,CUstream stream,void **args,void **extra) {
    assert(!gate && f && a && b && c && x && y && z && !sh && stream && args && !extra);
    return 0;
}
#define real_LaunchKernel launch
#define track_LaunchKernel(...) (ordinary++, launch(__VA_ARGS__))
static int cold_present(CUdeviceptr p) { return p == 64; }
#include "../experiment/layer_restore.h"
static void attempt(CUdeviceptr b, unsigned pending) {
    CUdeviceptr deps[]={1,b};
    void *args[1]={0};
    unsigned left = 99;
    running = 0;
    int before = early;
    int code = VRAMShiftLaunchLayerV1(&gate,1,1,1,1,1,1,0,&gate,args,deps,2,&left);
    assert(!gate && code==(!b ? CUDA_ERROR_INVALID_VALUE :
                           current!=context ? CUDA_ERROR_INVALID_CONTEXT : CUDA_SUCCESS));
    assert(early-before == !!pending && (code!=CUDA_SUCCESS || left==pending));
}
int main(void) {
    assert(VRAMShiftLaunchLayerV1(NULL,0,0,0,0,0,0,0,NULL,NULL,NULL,0,NULL)==CUDA_ERROR_NOT_INITIALIZED);
    output=1;
    layer_checked=1;
    attempt(1,2);
    attempt(2,0);
    attempt(64,2);
    attempt(4,2); /* retained */
    attempt(5,0);
    assert(ordinary==2);
    incompatible=1; attempt(1,0); incompatible=0;
    current=NULL; attempt(1,0); current=context;
    attempt(0,0);
    layer_first[0]=3; layer_first[1]=3; layer_first[2]=4; layer_inputs=3;
    assert(prioritize_layer(0)==1 && blocks[0].ptr==3 && blocks[3].ptr==4);
    layer_first[0]=3; layer_first[1]=1; layer_inputs=2;
    assert(prioritize_layer(1)==2 && blocks[0].ptr==3 && blocks[1].ptr==1 &&
           blocks[2].ptr==2 && blocks[3].ptr==4 && !layer_inputs);
    gate=1; layer_checked=0;
    restore_layers(1);
    assert(gate && checked==count && protected==count && !layer_checked && changed==2);
    return 0;
}
