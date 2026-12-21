/* Isolated, steady-state Windows CUDA experiment. No changes to the live DLL.
 * Usage: snapshot_bench.exe model-file MiB rounds file|mixed|tail
 * A single VMM reservation is viewed as 4 MiB blocks for the stock copy lanes.
 * Never run alongside an active job. No model data is written to disk. */
#include "restore_fixture.h"
#include "eligible.h"
#include <nvrtc.h>
#include "snapshot_ans.h"

enum Mode { RAW, REUSE, ZERO, FILE_VIEW, CODEC, MODES };
static const char *labels[] = {"raw", "reuse", "zero", "file", "ans"};
static Block backing;
static unsigned char *zero_page;
static CUdeviceptr flags;
static CUmodule module;
static CUfunction scan;
static unsigned nonzero[MAX_BLOCKS];
static unsigned char *view;

/* Every word is covered, including the last byte of each tile. Only the
 * selected 4 MiB geometry is supported. Never infer zero from a sample. */
static void scan_init(void) {
    const char *kernel =
        "extern \"C\" __global__ void mark(const unsigned *p, unsigned *out) {\n"
        "  unsigned i = blockIdx.x * 16384 + threadIdx.x, any = 0;\n"
        "  for (unsigned j = 0; j < 16384; j += 256) any |= p[i + j];\n"
        "  if (__syncthreads_or(any != 0) && !threadIdx.x) atomicOr(out + blockIdx.x / 64, 1u);\n"
        "}\n";
    nvrtcProgram p;
    size_t size;
    if (nvrtcCreateProgram(&p, kernel, "mark.cu", 0, NULL, NULL) ||
        nvrtcCompileProgram(p, 0, NULL) || nvrtcGetPTXSize(p, &size)) fault("nvrtc", -1);
    char *code = malloc(size);
    if (!code || nvrtcGetPTX(p, code) || nvrtcDestroyProgram(&p)) fault("ptx", -1);
    CUDA(((PFN_cuModuleLoadData)entry("cuModuleLoadData", 2000))(&module, code));
    CUDA(((PFN_cuModuleGetFunction)entry("cuModuleGetFunction", 2000))(&scan, module, "mark"));
    free(code);
    CUDA(real_MemAlloc(&flags, count * sizeof(unsigned)));
    CUDA(real_MemAllocHost((void **)&zero_page, chunk_bytes));
    memset(zero_page, 0, chunk_bytes);
}

static void scan_tiles(void) {
    void *params[] = { &backing.ptr, &flags };
    CUDA(real_MemsetD8(flags, 0, count * sizeof(unsigned)));
    CUDA(real_LaunchKernel(scan, (unsigned)count * 64, 1, 1, 256, 1, 1, 0, NULL, params, NULL));
    CUDA(real_MemcpyDtoH(nonzero, flags, count * sizeof(unsigned)));
}

static CUresult CUDAAPI fill_or_copy(CUdeviceptr dest, const void *src, size_t n, CUstream stream) {
    if (src == zero_page) return real_MemsetD8Async(dest, 0, n, stream);
    return upload(dest, src, n, stream);
}

/* A real, warm, read-only source. Keep both handles for the entire run.
 * No weight-file inference: we supplied these exact bytes to a protected mapping. */
static HANDLE file, mapping;
static void open_source(const wchar_t *path) {
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    LARGE_INTEGER length;
    if (file == INVALID_HANDLE_VALUE || !GetFileSizeEx(file, &length) ||
        length.QuadPart < (LONGLONG)bytes) fault("model-size", -1);
    size_t offset = (((size_t)length.QuadPart - bytes) / 2) & ~(size_t)65535;
    mapping = CreateFileMappingW(file, NULL, PAGE_READONLY, 0, 0, NULL);
    if (!mapping) fault("mapping", GetLastError());
    view = MapViewOfFile(mapping, FILE_MAP_READ, (DWORD)(offset >> 32), (DWORD)offset, bytes);
    if (!view) fault("view", GetLastError());
}

static void protect(CUmemAccess_flags mode) {
    CUmemAccessDesc desc = {.location = prop.location, .flags = mode};
    CUDA(real_MemSetAccess(backing.ptr, backing.span, &desc, 1));
}

static void checked_cycle(enum Mode mode, const char *pattern, int round, int immutable,
                          const unsigned char *oracle) {
    size_t saved = 0, sent = 0, zeros = 0;
    double t = clock_ms();
    if (mode == ZERO) scan_tiles();
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks + i;
        b->snapshot = backing.snapshot + i * chunk_bytes;
        b->pinned = 1;
        b->skip = 0;
        /* Previous snapshot is valid. A possible write invalidates the entire
         * generation, even when the workload actually wrote identical bytes. */
        unsigned state = 1u + 2u * immutable;
        if (mode == REUSE) b->skip = reusable[state];
        if (mode == FILE_VIEW) {
            if (!immutable) fault("mutable-file", -1);
            b->snapshot = view + i * chunk_bytes;
            b->pinned = 0;
            b->skip = 1;
        }
        if (mode == ZERO && !nonzero[i]) {
            b->snapshot = zero_page;
            b->skip = 1;
            zeros++;
        }
        if (!b->skip) saved += chunk_bytes;
    }
    sent = bytes - zeros * chunk_bytes;
    if (mode == CODEC) real_MemcpyDtoHAsync = encode_tile;
    if (saved) parallel_copy(1);
    CUDA(real_CtxSynchronize());
    real_MemcpyDtoHAsync = download;
    if (mode == CODEC) {
        saved = 0;
        for (size_t i = 0; i < count; i++) saved += host_tiles[i].used;
        sent = saved;
    }
    unmap_checked(&backing);
    double park_ms = elapsed(&t);
    CUDA(map_block(&backing));
    if (mode == CODEC) {
        /* Do not rely on compression scratch surviving park. */
        for (size_t i = 0; i < count; ++i) {
            host_tiles[i].status = nvcompErrorCannotDecompress;
            host_tiles[i].actual = 0;
        }
        CUDA(real_MemcpyHtoD(device_tiles, host_tiles, count * sizeof(Tile)));
        real_MemcpyHtoDAsync = decode_tile;
    }
    if (mode == ZERO) real_MemcpyHtoDAsync = fill_or_copy;
    parallel_copy(0);
    CUDA(real_CtxSynchronize());
    real_MemcpyHtoDAsync = upload;
    if (mode == CODEC) codec_check();
    if (immutable) protect(CU_MEM_ACCESS_FLAGS_PROT_READ);
    double restore_ms = elapsed(&t);

    /* Each slot verified the actual readback. Independently compare its reference
     * to the immutable oracle outside the timed interval, even on a skip. */
    for (size_t i = 0; i < count; i++)
        if (!equal_bytes(blocks[i].snapshot, oracle + i * chunk_bytes, chunk_bytes))
            fault("snapshot-oracle", -1);
    if (round >= 0) {
        printf("{\"mode\":\"%s\",\"pattern\":\"%s\",\"round\":%d,\"bytes\":%zu,"
               "\"saved\":%zu,\"uploaded\":%zu,\"verified\":%zu,\"zero_tiles\":%zu,"
               "\"codec_workspace\":%zu,\"park_ms\":%.4f,\"restore_ms\":%.4f}\n",
               labels[mode], pattern, round, bytes, saved, sent, bytes, zeros,
               mode == CODEC ? codec_workspace : 0, park_ms, restore_ms);
        fflush(stdout);
    }
}

int wmain(int argc, wchar_t **argv) {
    if (argc != 5) return 2;
    unsigned mib = wcstoul(argv[2], NULL, 10), rounds = wcstoul(argv[3], NULL, 10);
    int immutable = !wcscmp(argv[4], L"file"), mixed = !wcscmp(argv[4], L"mixed");
    if ((!immutable && !mixed && wcscmp(argv[4], L"tail")) ||
        mib < 16 || mib > 2048 || mib % 16 || rounds < 1 || rounds > 50) return 2;
    const char *pattern = immutable ? "file" : mixed ? "mixed" : "tail";
    CUcontext ctx = bench_context();
    size_t free_bytes, total;
    CUDA(real_MemGetInfo(&free_bytes, &total));
    MEMORYSTATUSEX info = { .dwLength = sizeof info };
    if (free_bytes < total - total / 5 || free_bytes < (size_t)(mib + 1024) << 20 ||
        !GlobalMemoryStatusEx(&info) || info.ullAvailPhys < (size_t)(4 * mib + 8192) << 20 ||
        info.ullAvailPageFile < (size_t)(4 * mib + 4096) << 20) return 3;
    CUdeviceptr ptr;
    pin_limit = CAP;
    CUDA(allocate(&ptr, (size_t)mib << 20));
    backing = blocks[0];
    if (!backing.pinned || !pool_init()) fault("pin", -1);
    open_source(argv[1]);
    unsigned char *oracle = malloc(bytes);
    if (!oracle) fault("oracle", -1);
    memcpy(oracle, view, bytes);
    count = bytes / chunk_bytes;
    for (size_t i = 0; i < count; i++) {
        size_t off = i * chunk_bytes;
        blocks[i] = (Block){.ptr = ptr + off, .request = chunk_bytes,
                            .snapshot = backing.snapshot + off, .pinned = 1};
        if (!immutable && i % 2) {
            memset(oracle + off, 0, chunk_bytes);
            if (!mixed) oracle[off + chunk_bytes - 1] = 1;
        }
    }
    download = real_MemcpyDtoHAsync;
    upload = real_MemcpyHtoDAsync;
    scan_init();
    codec_init();
    CUDA(real_MemcpyHtoD(ptr, oracle, bytes));
    if (immutable) protect(CU_MEM_ACCESS_FLAGS_PROT_READ);
    parallel_copy(1);
    if (!equal_bytes(backing.snapshot, oracle, bytes)) fault("prime", -1);
    for (int r = -1; r < (int)rounds; r++) {
        for (int j = 0; j < MODES; j++) {
            enum Mode mode = r % 2 ? MODES - 1 - j : j;
            if (mode == FILE_VIEW && !immutable) continue;
            if (!immutable && mode == REUSE) {
                /* Deliberately stale prior snapshot. Reusing it must fail. */
                backing.snapshot[bytes - 1] ^= 1;
            }
            checked_cycle(mode, pattern, r, immutable, oracle);
        }
    }
    codec_destroy();
    CUDA(real_MemFree(flags));
    CUDA(real_MemFreeHost(zero_page));
    CUDA(((PFN_cuModuleUnload)entry("cuModuleUnload", 2000))(module));
    unmap_checked(&backing);
    CUDA(real_MemAddressFree(ptr, backing.span));
    drop_snapshot(&backing);
    pool_destroy();
    free(oracle);
    UnmapViewOfFile(view);
    CloseHandle(mapping);
    CloseHandle(file);
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    CUDA(((PFN_cuDevicePrimaryCtxRelease)entry("cuDevicePrimaryCtxRelease", 11000))(0));
    (void)ctx;
    return 0;
}
