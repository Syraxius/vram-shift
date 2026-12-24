/* Read global used bytes without changing the application's CUDA context.
 * A missing vendor monitor, a mismatched device or any error declines the
 * trial. No CLI, periodic polling, device UUID or persistent NVML session. */
#pragma once
static char warm_bus[64];

static int linux_memory(uint64_t *total, uint64_t *available) {
    typedef struct { uint64_t total, free, used; } Memory;
    Memory m = {0};
    void *lib = dlopen("libnvidia-ml.so.1", RTLD_NOW | RTLD_LOCAL);
    if (lib) {
        int (*init)(void) = dlsym(lib, "nvmlInit_v2");
        int (*shutdown)(void) = dlsym(lib, "nvmlShutdown");
        int (*handle)(const char *, void **) = dlsym(lib, "nvmlDeviceGetHandleByPciBusId_v2");
        int (*info)(void *, Memory *) = dlsym(lib, "nvmlDeviceGetMemoryInfo");
        int (*count)(unsigned *) = dlsym(lib, "nvmlDeviceGetCount_v2");
        void *gpu = NULL;
        unsigned devices = 0;
        if (init && shutdown && handle && info && count &&
            warm_bus[0] && !init()) {
            if (count(&devices) || devices != 1 || handle(warm_bus, &gpu) || info(gpu, &m))
                m = (Memory){0};
            shutdown();
        }
        dlclose(lib);
    }
    if (!m.total || m.free > m.total || m.used > m.total - m.free) return 0;
    *total = m.total;
    *available = m.free;
    return 1;
}

static void sample_linux(WarmSample *sample) {
    int (*bus)(char *, int, int) = api[I_cuDeviceGetPCIBusId].target;
    uint64_t total, available;
    if (!bus || bus(warm_bus, sizeof warm_bus, 0) || !linux_memory(&total, &available))
        *sample = (WarmSample){0};
    else observe_warm(sample, total, available, 0);
}

static void recheck_after_unlock(void) {
    /* Even NVML initialization may call into CUDA. Never enter it while
       CUDA is locked, including the interval between save and restore. */
    if (!seat || solo) return;
    uint64_t total, available;
    if (!linux_memory(&total, &available) || total != warm.total || available < auto_margin / 2)
        room_for_growth();
}
