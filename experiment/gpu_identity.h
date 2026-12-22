/* Resolve each process-local CUDA ordinal against its immutable launch
 * manifest. The old single-device test harness has no manifest. */
#define MAX_GPUS 64
static size_t gpu_count = 1, limits[MAX_GPUS];
static CUuuid identities[MAX_GPUS];
static int identified;
static int gpu_plan(const char *ids, const char *budgets) {
    if (!ids && !budgets) return 1;
    if (!ids || !budgets) return 0;
    size_t total = 0, n = 0;
    for (;;) {
        if (n == MAX_GPUS || strncmp(ids, "GPU-", 4)) return 0;
        ids += 4;
        for (int i = 0; i < 16; i++) {
            if ((i == 4 || i == 6 || i == 8 || i == 10) && *ids++ != '-') return 0;
            const char *digits = "0123456789abcdef";
            if (!ids[0] || !ids[1]) return 0;
            const char *hi = strchr(digits, ids[0]), *lo = strchr(digits, ids[1]);
            if (!hi || !lo) return 0;
            identities[n].bytes[i] = (char)(16 * (hi-digits) + (lo-digits));
            ids += 2;
        }
        for (size_t j = 0; j < n; ++j)
            if (!memcmp(&identities[j], &identities[n], sizeof(CUuuid))) return 0;
        char *end;
        unsigned long mib = strtoul(budgets, &end, 10);
        if (mib < 256 || mib > 20480) return 0;
        total += limits[n++] = (size_t)mib << 20;
        if (!*ids && !*end) break;
        if (*ids++ != ',' || *end != ',') return 0;
        budgets = end+1;
    }
    if (total != CAP) return 0;
    gpu_count = n;
    identified = 1;
    return 1;
}
static int allowed_device(CUdevice id) {
    if ((size_t)id >= gpu_count) return 0;
    if (!identified) return id == 0;
    CUuuid actual;
    return real_DeviceGetUuid(&actual, id) == CUDA_SUCCESS &&
        !memcmp(&actual, &identities[id], sizeof actual);
}
/* Only the allocation hooks mutate these counters under heap. Queries
 * stay independent of the control thread's split and reorder operations. */
static size_t device_charge[MAX_GPUS];
static size_t remaining(CUdevice device) {
    if (gpu_count == 1) return CAP-charge;
    if ((size_t)device >= gpu_count || device_charge[device] >= limits[device]) return 0;
    return limits[device] - device_charge[device];
}
