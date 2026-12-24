/* Isolated Windows inference experiment only. This changes a sizing signal
 * and can change a model's output. Never include it in a distribution. */
#pragma once

static size_t card_headroom(void) {
    CUdevice device;
    CUuuid id;
    if (real_CtxGetDevice(&device) || device != 0 || real_DeviceGetUuid(&id, device)) return 0;
    char uuid[48] = "GPU-";
    for (int i = 0, j = 4; i < 16; ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10) uuid[j++] = '-';
        snprintf(uuid + j, 3, "%02x", (unsigned char)id.bytes[i]);
        j += 2;
    }
    HMODULE lib = LoadLibraryExW(L"nvml.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!lib) return 0;
    typedef struct { uint64_t total, free, used; } Memory;
    Memory m = {0};
    int (*init)(void) = (void *)GetProcAddress(lib, "nvmlInit_v2");
    int (*shutdown)(void) = (void *)GetProcAddress(lib, "nvmlShutdown");
    int (*mode)(void *, unsigned *, unsigned *) = (void *)GetProcAddress(lib, "nvmlDeviceGetDriverModel");
    int (*handle)(const char *, void **) = (void *)GetProcAddress(lib, "nvmlDeviceGetHandleByUUID");
    int (*info)(void *, Memory *) = (void *)GetProcAddress(lib, "nvmlDeviceGetMemoryInfo");
    void *gpu = NULL;
    if (init && shutdown && handle && mode && info && !init()) {
        unsigned current = ~0u, pending = ~0u;
        if (handle(uuid, &gpu) || !gpu || mode(gpu, &current, &pending) ||
            current != 0 /* WDDM */ || info(gpu, &m)) m = (Memory){0};
        shutdown();
    }
    FreeLibrary(lib);
    if (!m.total || m.free > m.total || m.used > m.total - m.free) return 0;
    return m.free;
}

/* One nonblocking publisher. A racing or reentrant caller uses CUDA's
 * own value. No vendor library calls with the admission gate held. */
static void pressure_query(size_t *available, size_t total) {
    static volatile LONG tried;
    static volatile LONG64 sample, stamp;
    if (*available > total) return;
    if (InterlockedCompareExchange(&tried, 1, 0) == 0) {
        size_t n = card_headroom();
        InterlockedExchange64(&sample, (LONG64)n);
        InterlockedExchange64(&stamp, (LONG64)GetTickCount64());
        fprintf(stderr, "VRAMSHIFT_HEADROOM %zu %zu %zu\n", *available, n, total);
    }
    uint64_t then = InterlockedCompareExchange64(&stamp, 0, 0);
    size_t limit = (size_t)InterlockedCompareExchange64(&sample, 0, 0);
    if (then && GetTickCount64() - then < 5000 && limit && limit < *available)
        *available = limit;
}
