/* Exercise the actual Windows worker code on a primary CUDA context without
 * loading an injection DLL, a framework, a model or any user inputs.
 * Run on an idle device. Each line is one independently verified trial. */
#define NVSB_APP
#include "restore_fixture.h"

enum { MAX_ITEMS = 256 };
typedef struct { CUdeviceptr ptr; size_t n; unsigned char value; } Item;
static Item items[MAX_ITEMS];
static unsigned char buffer[4u << 20];
static int native, resident;

static void create_item(int i, size_t n, unsigned seed) {
    Item *p = &items[i];
    p->n = n;
    p->value = (unsigned char)(1 + (seed + i) % 251);
    CUDA(native ? real_MemAlloc(&p->ptr, n) : track_MemAlloc(&p->ptr, n));
    if (!p->ptr || (p->ptr & 255)) fault("alignment", i);
    CUDA(real_MemsetD8(p->ptr, p->value, n));
}

static void remove_item(int i) {
    CUDA(native ? real_MemFree(items[i].ptr) : track_MemFree(items[i].ptr));
    items[i].ptr = 0;
}

static size_t check(int n) {
    size_t total = 0;
    for (int i = 0; i < n; i++) {
        Item *p = items+i;
        if (!p->ptr) continue;
        if (!p->n || p->n > sizeof buffer) fault("bad-size", i);
        CUDA(real_MemcpyDtoH(buffer, p->ptr, p->n));
        for (size_t k = 0; k < p->n; k++) if (buffer[k] != p->value) fault("wrong-byte", i);
        total += p->n;
    }
    return total;
}

static void check_charges(void) {
    if (native) return;
    size_t copied = 0, cost = 0, pins = 0;
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
        copied += b->request;
        cost += b->span;
#ifdef PACK_UNIT
        if (b->page && (!b->page->used || b->page->end != b->request)) fault("bad-page", i);
        if (b->pinned) pins += b->page ? b->span : b->request;
#else
        if (b->pinned) pins += b->request;
#endif
    }
    if (cost != charge || cost != device_charge[0] || copied != bytes || pins != pinned_bytes ||
        pins > pin_limit || cost > CAP || copied > cost) fault("accounting", -1);
}

static void cycle(CUcontext ctx, int pressure) {
    copied_bytes = 0;
    stats = (TileStats){0};
    save_snapshot();
    park();
    if (pressure && count >= 2) {
        test_pressure = 1;
        if (restore() || test_pressure) fault("expected-rollback", -1);
    }
    if (!restore()) fault("remap", -1);
    CUDA(real_CtxPushCurrent(ctx));
    check_charges();
}

static size_t length(int kind, int i, unsigned seed) {
    if (kind == 0) return 1 + (i*79u + seed) % 4096;
    if (kind == 1) return 3 + (i*13291u + seed) % 152113;
    if (kind == 2) return i%16 ? 8192 + i*179u : (3u << 20) - 11 - i;
    if (kind == 4) return (i % 2 ? 768u : 1280u) * 1024 - (i % 41);
    return (3u << 20) - 1 - i;
}

static void trial(CUcontext ctx, int run, int kind, int variant, int pinned, int pressure) {
    int n = kind == 3 ? 14 : 192;
    static const char *names[] = {"tiny","varied","mixed","large","complementary"};
    static const char *modes[] = {"native","original","compact"};
    native = variant == 0;
#ifdef PACK_UNIT
    compact_pages = variant == 2;
#else
    if (variant == 2) return;
#endif
    pin_limit = pinned ? (size_t)512 << 20 : 0;
    double tick = clock_ms();
    for (int i=0; i<n; ++i) create_item(i, length(kind,i,run),run);
    CUDA(real_CtxSynchronize());
    double create = elapsed(&tick);
    check_charges();
    size_t verified = check(n);
    size_t allocated = charge, mappings = count, snapshot = bytes;
    double first = 0, second = 0;
    if (!native && !resident) {
        tick = clock_ms();
        cycle(ctx, pressure);
        first = elapsed(&tick);
        verified += check(n);
    }
    /* Release base addresses, fragment pages, then allocate different lengths.
       A stale read or overlapping write is caught on either side of remap. */
    tick = clock_ms();
    for (int i=0; i<n; i+=3) remove_item(i);
    for (int i=n-1; i>=0; --i)
        if (!items[i].ptr) create_item(i, length(kind,n-1-i,run+97),run+77);
    CUDA(real_CtxSynchronize());
    double reuse = elapsed(&tick);
    check_charges();
    verified += check(n);
    if (!native && !resident) {
        tick = clock_ms();
        cycle(ctx, 0);
        second = elapsed(&tick);
        verified += check(n);
    }
    tick = clock_ms();
    for (int i=n-1; i>=0; --i) remove_item(i);
    CUDA(real_CtxSynchronize());
    double release = elapsed(&tick);
    check_charges();
    if (count || charge || bytes || pinned_bytes || incompatible || calls) fault("leak", -1);
    if (repaired) fault("unexpected-repair", -1);
    if (run) printf("{\"run\":%d,\"case\":\"%s\",\"mode\":\"%s\",\"pinned\":%d,"
        "\"mappings\":%zu,\"charge\":%zu,\"snapshot\":%zu,\"verified\":%zu,"
        "\"create_us\":%.0f,\"reuse_us\":%.0f,\"free_us\":%.0f,\"cycle1_us\":%.0f,"
        "\"cycle2_us\":%.0f}\n", run,names[kind],modes[variant],pinned,mappings,
        allocated,snapshot,verified,1000*create,1000*reuse,1000*release,1000*first,1000*second);
    fflush(stdout);
}

#ifdef PACK_UNIT
static void page_regressions(CUcontext ctx) {
    native = 0;
    pin_limit = 0;
    compact_pages = 1;
    create_item(0, 8193, 11);
    if (!blocks[0].page) fault("unsupported-test-granularity", -1);
    size_t limit = capacity;
    capacity = charge;
    CUdeviceptr base = items[0].ptr, extra = 0;
    create_item(1, 10001, 12);
    if (track_MemAlloc(&extra, gran) != CUDA_ERROR_OUT_OF_MEMORY ||
        track_MemFree(base + PACK_UNIT) != CUDA_ERROR_INVALID_VALUE ||
        track_MemFree(items[1].ptr + 1) != CUDA_ERROR_INVALID_VALUE || count != 1)
        fault("capacity-or-interior-free", -1);
    remove_item(0);
    if (track_MemFree(base) != CUDA_ERROR_INVALID_VALUE) fault("double-free", -1);
    check(2);
    create_item(0, 9977, 99);
    if (items[0].ptr != base) fault("hole-reuse", -1);
    capacity = limit;
    create_item(2, 3u << 20, 14);
    CUDA(real_CtxSynchronize());
    split_backing();
    retain_backing(gran);
    if (retained != 1 || count != 1) fault("expected-retained-page", -1);
    save_snapshot();
    park();
    trim_parked();
    if (held || retained || count != 2 || !restore()) fault("trim-restore", -1);
    join_backing();
    CUDA(real_CtxPushCurrent(ctx));
    check(3);
    // Force a larger descriptor after a previously scanned snapshot.
    skip_zero = gpu_check = delta_tiles = double_buffer = batch_tiles = 1;
    cycle(ctx, 1);
    check(3);
    create_item(3, 260001, 77);
    cycle(ctx, 0);
    check(4);
    remove_item(3);
    cycle(ctx, 0);
    check(3);
    remove_item(1);
    remove_item(0);
    remove_item(2);
    check_charges();
    if (count || charge || pinned_bytes || repaired) fault("regression-cleanup", -1);
    skip_zero = gpu_check = delta_tiles = double_buffer = batch_tiles = 0;
}
#endif

int main(int argc, char **argv) {
    if (argc < 2 || argc > 4) return 2;
    int paired = 0;
    for (int arg = 2; arg < argc; ++arg) {
        if (!strcmp(argv[arg], "--resident")) resident = 1;
        else if (!strcmp(argv[arg], "--complementary")) paired = 1;
        else return 2;
    }
    int rounds = atoi(argv[1]);
    if (rounds < 1 || rounds > 30) return 2;
    CUcontext ctx = bench_context();
    size_t avail, total;
    CUDA(real_MemGetInfo(&avail, &total));
    MEMORYSTATUSEX host = { .dwLength = sizeof host };
    if (!GlobalMemoryStatusEx(&host) || host.ullAvailPhys < (4ull << 30) ||
        avail < (2ull << 30)) return 3;
    capacity = 1024ull << 20;
    running = adaptive = fast_save = prefetch_banks = 1;
    chunk_bytes = TILE_BYTES;
    for (int run = 0; run <= rounds; run++) {
        for (int kind = paired ? 4 : 0; kind < (paired ? 5 : 4); kind++) {
            if (!(run&1)) trial(ctx,run,kind,0,0,0);
            for (int pin=0; pin<=1; ++pin)
                for (int j=0; j<2; ++j)
                    trial(ctx,run,kind,1+(j ^ (run&1)),pin,run==0);
            if (run&1) trial(ctx,run,kind,0,0,0);
        }
    }
#ifdef PACK_UNIT
    page_regressions(ctx);
#endif
    fprintf(stderr,"PASS, granularity %zu, resident %d\n",gran,resident);
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    CUDA(((PFN_cuDevicePrimaryCtxRelease)entry("cuDevicePrimaryCtxRelease", 11000))(0));
    return 0;
}
