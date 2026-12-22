/* The real activity and UVM code is preloaded by test_linux_managed.py. This
 * library models the driver. No CUDA SDK or physical GPU is involved. */
#include <stdint.h>
#include <stdlib.h>
#include <assert.h>

int cuCtxGetCurrent(void **out) { *out = (void *)(uintptr_t)42; return 0; }
int cuCtxPushCurrent_v2(void *p) { return (uintptr_t)p != 42; }
int cuDeviceGetCount(int *count) { *count = getenv("MANY") ? 2 : 1; return 0; }
int cuDeviceGetAttribute(int *out, int attr, int device) {
    assert(attr == 89 && !device);
    *out = !getenv("LIMITED");
    return 0;
}
int cuCtxSynchronize(void) { return getenv("FAIL_SYNC") ? 1 : 0; }
int cudaMallocManaged(void **out, size_t bytes, unsigned flags) {
    if (!flags) return 1;
    *out = (void *)(uintptr_t)bytes;
    return 0;
}
