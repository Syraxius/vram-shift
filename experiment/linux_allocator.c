/* Experimental, standalone ELF interposer. No pointer registry is needed:
 * both allocation kinds use cudaFree. The caller opts in to different pointer
 * attributes and must not export allocations or depend on device-only memory. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

static pthread_once_t once = PTHREAD_ONCE_INIT;
static int (*plain)(void **, size_t);
static int (*managed)(void **, size_t, unsigned);
static int (*count_devices)(int *);
static int (*attribute)(int *, int, int);
static _Thread_local int nested;

static void resolve(void) {
    void *runtime = RTLD_NEXT;
    plain = dlsym(runtime, "cudaMalloc");
    if (plain) {
        /* Bind companion functions to the same runtime as the original. */
        Dl_info info;
        if (!dladdr(plain, &info) || !info.dli_fname) return;
        runtime = dlopen(info.dli_fname, RTLD_NOW | RTLD_NOLOAD);
        if (!runtime) return;
    } else {
        /* Some applications load the backend with RTLD_LOCAL. */
        void *a = dlopen("libcudart.so.12", RTLD_NOW | RTLD_NOLOAD);
        void *b = dlopen("libcudart.so.13", RTLD_NOW | RTLD_NOLOAD);
        if (!!a == !!b) return;
        runtime = a ? a : b;
        plain = dlsym(runtime, "cudaMalloc");
    }
    managed = dlsym(runtime, "cudaMallocManaged");
    count_devices = dlsym(runtime, "cudaGetDeviceCount");
    attribute = dlsym(runtime, "cudaDeviceGetAttribute");
}

int cudaMalloc(void **out, size_t bytes) {
    pthread_once(&once, resolve);
    if (!plain) return 3; /* cudaErrorInitializationError */
    const char *mode = getenv("VRAMSHIFT_ALLOCATOR");
    if (nested || !out || bytes < (1u << 20) || !mode || strcmp(mode, "managed")
            || !managed || !count_devices || !attribute)
        return plain(out, bytes);
    nested = 1;
    int devices = 0, concurrent = 0;
    int eligible = !count_devices(&devices) && devices == 1 &&
        !attribute(&concurrent, 89 /* concurrentManagedAccess */, 0) && concurrent == 1;
    /* Never hide an allocation failure or retry a failed CUDA operation. */
    int rc = eligible ? managed(out, bytes, 1 /* cudaMemAttachGlobal */) : plain(out, bytes);
    nested = 0;
    return rc;
}
