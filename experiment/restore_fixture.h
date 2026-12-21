/* Standalone Windows transfer probes. No live application hooks. */
#define NVSB_INFERENCE
#define NVSB_BENCH
#include "live_windows.c"

static double clock_ms(void) {
    LARGE_INTEGER now, hz;
    QueryPerformanceFrequency(&hz);
    QueryPerformanceCounter(&now);
    return 1000.0 * now.QuadPart / hz.QuadPart;
}

static double elapsed(double *prev) {
    double now = clock_ms(), diff = now - *prev;
    *prev = now;
    return diff;
}

static CUcontext bench_context(void) {
    HMODULE cuda = LoadLibraryExW(L"nvcuda.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!cuda) fault("load-driver", GetLastError());
    query = (PFN_cuGetProcAddress)(void *)GetProcAddress(cuda, "cuGetProcAddress_v2");
    if (!query) fault("query", -1);
    PFN_cuInit init = (PFN_cuInit)(void *)GetProcAddress(cuda, "cuInit");
    if (!init) fault("init", -1);
    CUDA(init(0));
#define RESOLVE(n,v) real_##n = (PFN_cu##n)entry("cu" #n, v);
    PLAIN(RESOLVE)
    TRACKED(RESOLVE)
    CUcontext ctx;
    CUDA(((PFN_cuDevicePrimaryCtxRetain)entry("cuDevicePrimaryCtxRetain", 7000))(&ctx, 0));
    CUDA(real_CtxPushCurrent(ctx));
    return ctx;
}
