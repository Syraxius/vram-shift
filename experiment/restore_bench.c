/* Isolated Windows CUDA microbenchmark. Uses the same allocator, transfers,
 * pressure rollback and unmap probes as live_windows.c, without hooking any app.
 * CLI: mode MiB allocations chunkKiB rounds. Do not run over live workflows. */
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

static void check_seed(void) {
    for (size_t i = 0; i < count; i++) {
        const unsigned char *p = blocks[i].snapshot;
        size_t n = blocks[i].request;
        unsigned char seed = (unsigned char)(1 + i % 251);
        for (size_t j = 0; j < n; j += 4096)
            if (p[j] != seed) fault("wrong-snapshot-page", -1);
        if (p[n-1] != seed) fault("wrong-snapshot-tail", -1);
    }
}

int main(int argc, char **argv) {
    if (argc != 6 && (argc != 7 || strcmp(argv[6], "--cycles-only"))) return 2;
    int cycles_only = argc == 7;
    const char *mode = argv[1];
    if (!strcmp(mode, "serial")) transfer_mode = SERIAL;
    else if (!strcmp(mode, "vector")) transfer_mode = VECTOR;
    else if (!strcmp(mode, "staged")) transfer_mode = STAGED;
    else if (!strcmp(mode, "direct")) { transfer_mode = STAGED; pin_limit = CAP; }
    else if (!strcmp(mode, "parallel")) { transfer_mode = PARALLEL; pin_limit = CAP; }
    else if (!strcmp(mode, "duplex")) { transfer_mode = PARALLEL; fast_save = 1; }
    else if (!strcmp(mode, "duplex-pinned")) { transfer_mode = PARALLEL; fast_save = 1; pin_limit = CAP; }
    else if (!strcmp(mode, "bounded")) transfer_mode = PARALLEL;
    else return 2;
    size_t mib = strtoul(argv[2], NULL, 10);
    size_t nblocks = strtoul(argv[3], NULL, 10);
    size_t kib = strtoul(argv[4], NULL, 10);
    size_t rounds = strtoul(argv[5], NULL, 10);
    if (mib < 4 || mib > 20480 || nblocks < 2 || nblocks > MAX_BLOCKS || 2*nblocks > mib ||
        kib < 64 || kib > 16384 || rounds < 1 || rounds > 50) return 2;
    chunk_bytes = kib << 10;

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
    size_t free_bytes, total_bytes;
    CUDA(real_MemGetInfo(&free_bytes, &total_bytes));
    MEMORYSTATUSEX info = { .dwLength = sizeof info };
    if (!GlobalMemoryStatusEx(&info) || free_bytes < (mib+1024) << 20 ||
        info.ullAvailPhys < (mib+8192) << 20 || info.ullAvailPageFile < (mib+4096) << 20) {
        fprintf(stderr, "Insufficient headroom, skipping.\n");
        return 3;
    }
    double tick = clock_ms();
    size_t pages = mib / 2;
    for (size_t i = 0; i < nblocks; i++) {
        CUdeviceptr ptr;
        /* Non-aligned sizes exercise every chunk tail. Keep rounded sizes in budget. */
        size_t n = ((pages / nblocks + (i < pages % nblocks)) << 21) - 1 - (i * 119 % 4096);
        CUDA(allocate(&ptr, n));
        CUDA(real_MemsetD8(ptr, (unsigned char)(1 + i % 251), n));
    }
    CUDA(real_CtxSynchronize());
    double setup = elapsed(&tick);
    save_snapshot();
    double first_save = elapsed(&tick);
    check_seed();
    /* Force partial-remap pressure, then restore from the original snapshot. */
    CUDA(real_CtxPushCurrent(ctx));
    park();
    test_pressure = 1;
    if (restore() || test_pressure || !restore()) fault("retry", -1);
    for (size_t run = 0; run < rounds; run++) {
        CUDA(real_CtxPushCurrent(ctx));
        tick = clock_ms();
        save_snapshot();
        double save = elapsed(&tick);
        park();
        double unmap = elapsed(&tick);
        if (!restore()) fault("benchmark-pressure", -1);
        double full = elapsed(&tick);
        double maps = 0, upload = 0, check = 0;
        if (!cycles_only) {
            /* Independently time a one-way wake at the same addresses. */
            CUDA(real_CtxPushCurrent(ctx));
            park();
            tick = clock_ms();
            if (!map_all()) fault("benchmark-map", -1);
            maps = elapsed(&tick);
            upload_serial();
            upload = elapsed(&tick);
            verify_serial(transfer_mode != SERIAL);
            check = elapsed(&tick);
        }
        check_seed();
        printf("{\"mode\":\"%s\",\"round\":%zu,\"mib\":%zu,\"blocks\":%zu,\"bytes\":%zu,"
               "\"chunk_kib\":%zu,\"pinned_bytes\":%zu,\"pool_bytes\":%zu,\"fallback\":%d,"
               "\"setup_ms\":%.3f,\"first_save_ms\":%.3f,\"save_ms\":%.3f,\"unmap_ms\":%.3f,"
               "\"restore_ms\":%.3f,\"mapping_ms\":%.3f,\"upload_ms\":%.3f,\"separate_check_ms\":%.3f}\n",
               mode, run, mib, count, bytes, kib, pinned_bytes, pool.chunk * 2 * TRANSFER_SLOTS, pool.fallback,
               setup, first_save, save, unmap, full, maps, upload, check);
        fflush(stdout);
    }
    for (size_t i = 0; i < count; ++i) {
        unmap_checked(&blocks[i]);
        CUDA(real_MemAddressFree(blocks[i].ptr, blocks[i].span));
        drop_snapshot(&blocks[i]);
    }
    pool_destroy();
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    CUDA(((PFN_cuDevicePrimaryCtxRelease)entry("cuDevicePrimaryCtxRelease", 11000))(0));
    return 0;
}
