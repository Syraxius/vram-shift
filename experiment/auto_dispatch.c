/* Linux CUDA Driver API call costs, one process and no CUDA SDK. */
#define _GNU_SOURCE
#include <assert.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#include <stdlib.h>

enum { QUERIES = 500000, LAUNCHES = 20000, HOSTS = 4 };
static int (*current)(void **);
static uint64_t now(void) {
    struct timespec t;
    assert(!clock_gettime(CLOCK_MONOTONIC, &t));
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

static void *queries(void *expected) {
    for (int i = 0; i < QUERIES; ++i) {
        void *ctx;
        assert(!current(&ctx) && ctx == expected);
    }
    return NULL;
}

static const char ptx[] =
    ".version 7.0\n.target sm_70\n.address_size 64\n"
    ".visible .entry addone(.param .u64 ptr) {\n"
    ".reg .b64 %p; .reg .b32 %x; ld.param.u64 %p, [ptr];\n"
    "ld.global.u32 %x, [%p]; add.u32 %x, %x, 1; st.global.u32 [%p], %x; ret; }\n";

int main(void) {
    void *driver = dlopen("libcuda.so.1", RTLD_NOW | RTLD_LOCAL);
    assert(driver);
#define LOAD(f, ...) int (*f)(__VA_ARGS__) = dlsym(driver, #f); assert(f)
    LOAD(cuInit, unsigned);
    LOAD(cuDevicePrimaryCtxRetain, void **, int);
    LOAD(cuDevicePrimaryCtxRelease_v2, int);
    LOAD(cuCtxSetCurrent, void *);
    LOAD(cuModuleLoadData, void **, const char *);
    LOAD(cuModuleGetFunction, void **, void *, const char *);
    LOAD(cuModuleUnload, void *);
    LOAD(cuMemAlloc_v2, uint64_t *, size_t);
    LOAD(cuMemFree_v2, uint64_t);
    LOAD(cuMemsetD32_v2, uint64_t, unsigned, size_t);
    LOAD(cuMemcpyDtoH_v2, void *, uint64_t, size_t);
    LOAD(cuLaunchKernel, void *, unsigned, unsigned, unsigned, unsigned, unsigned, unsigned,
         unsigned, void *, void **, void **);
    LOAD(cuCtxSynchronize, void);
    current = dlsym(driver, "cuCtxGetCurrent");
    void *ctx, *module, *kernel;
    uint64_t ptr;
    assert(current && !cuInit(0) && !cuDevicePrimaryCtxRetain(&ctx, 0) && ctx && !cuCtxSetCurrent(ctx));
    assert(!cuModuleLoadData(&module, ptx) && !cuModuleGetFunction(&kernel, module, "addone"));
    assert(!cuMemAlloc_v2(&ptr, sizeof(unsigned)));
    if (getenv("CUDA_INJECTION64_PATH")) {
        char path[4096];
        int n = snprintf(path, sizeof path, "%s/vramshift-auto/app-%d", getenv("XDG_CONFIG_HOME"), getpid());
        assert(n > 0 && n < (int)sizeof path && !access(path, F_OK));
    }
    void *args[] = {&ptr};
    unsigned result;
    for (int round = 0; round < 6; ++round) {
        uint64_t t = now();
        queries(ctx);
        double single = (now() - t) / (double)QUERIES;
        pthread_t threads[HOSTS];
        t = now();
        for (int i = 0; i < HOSTS; ++i) assert(!pthread_create(&threads[i], NULL, queries, NULL));
        for (int i = 0; i < HOSTS; ++i) assert(!pthread_join(threads[i], NULL));
        double parallel = (now() - t) / (double)(QUERIES * HOSTS);
        assert(!cuMemsetD32_v2(ptr, 0, 1) && !cuCtxSynchronize());
        t = now();
        for (int i = 0; i < LAUNCHES; ++i)
            assert(!cuLaunchKernel(kernel, 1,1,1, 1,1,1, 0, NULL, args, NULL));
        assert(!cuCtxSynchronize());
        double launch = (now() - t) / (double)LAUNCHES;
        assert(!cuMemcpyDtoH_v2(&result, ptr, sizeof(result)) && result == LAUNCHES);
        if (round) printf("{\"single_ns\":%.2f,\"four_ns\":%.2f,\"launch_ns\":%.2f,\"increments\":%u}\n",
                          single, parallel, launch, result);
    }
    assert(!cuMemFree_v2(ptr) && !cuModuleUnload(module) && !cuDevicePrimaryCtxRelease_v2(0));
    return 0;
}
