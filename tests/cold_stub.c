/* Test the exported Windows API's lifetime and pin accounting on the CPU. */
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define CUDAAPI
#define __declspec(x)
#define CUDA(expr) assert((expr) == 0)
typedef int CUresult;
typedef uintptr_t CUdeviceptr;
typedef void *CUcontext;
enum { CUDA_SUCCESS, CUDA_ERROR_NOT_INITIALIZED, CUDA_ERROR_INVALID_VALUE,
       CUDA_ERROR_INVALID_CONTEXT, CUDA_ERROR_OUT_OF_MEMORY, CUDA_ERROR_NOT_SUPPORTED };
static int output, gpu_count = 1, gate, active, allocated, map_error, sync_error;
static size_t cold_bytes, pinned_bytes, pin_limit;
static CUcontext context = &output, current = &output;
static void begin_call(int write) { assert(!write && !active); ++active; }
static void leave(void) { assert(!gate && active == 1); --active; }
static void AcquireSRWLockExclusive(int *lock) { assert(active && !(*lock)++); }
static void ReleaseSRWLockExclusive(int *lock) { assert((*lock)-- == 1); }
static int real_CtxGetCurrent(CUcontext *c) { *c = current; return 0; }
static int real_CtxSynchronize(void) { assert(active && !gate); return sync_error; }
static int real_MemAllocHost(void **p, size_t n) {
    assert(gate && (*p = malloc(n))); ++allocated; return 0;
}
static int real_MemFreeHost(void *p) { assert(gate && allocated--); free(p); return 0; }
static int mapped(CUdeviceptr *p, void *buf, unsigned flags) {
    assert(!flags); *p = (uintptr_t)buf; return map_error;
}
#define GetProcAddress(module, name) mapped
#include "../experiment/cold.h"
int main(void) {
    CUdeviceptr ptr = 0, other = 0;
    char bytes[] = "A mapped weight";
    size_t n = sizeof(bytes);
    assert(VRAMShiftColdV1(&ptr, bytes, n) == CUDA_ERROR_NOT_INITIALIZED);
    output = 1;
    pin_limit = n * 2;
    pinned_bytes = n;
    map_error = 9;
    assert(VRAMShiftColdV1(&ptr, bytes, n) == 9 && !cold_bytes && !allocated);
    map_error = 0;
    gpu_count = 2;
    assert(VRAMShiftColdV1(&ptr, bytes, n) == CUDA_ERROR_INVALID_CONTEXT);
    gpu_count = 1;
    assert(!VRAMShiftColdV1(&ptr, bytes, n) && cold_present(ptr));
    assert(cold_bytes == n && !memcmp((void *)ptr, bytes, n));
    bytes[0] = 'B';
    assert(*(char *)ptr == 'A');
    assert(VRAMShiftColdV1(&other, bytes, 1) == CUDA_ERROR_OUT_OF_MEMORY);
    assert(VRAMShiftColdV1(&other, bytes, COLD_LIMIT + 1) == CUDA_ERROR_INVALID_VALUE);
    sync_error = 17;
    assert(VRAMShiftFreeColdV1(ptr) == 17 && cold_present(ptr));
    sync_error = 0;
    current = &gate;
    assert(VRAMShiftFreeColdV1(ptr) == CUDA_ERROR_INVALID_VALUE && cold_present(ptr));
    current = context;
    assert(!VRAMShiftFreeColdV1(ptr) && !cold_present(ptr));
    assert(VRAMShiftFreeColdV1(ptr) == CUDA_ERROR_INVALID_VALUE);
    assert(!cold_bytes && !allocated && !active && !gate && pinned_bytes == n);
    return 0;
}
