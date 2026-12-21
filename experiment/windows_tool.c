/*
 * Opt-in CUDA instrumentation for the supplied Python fixtures and NVIDIA's
 * vectorAdd sample. CUDA loads this in the new test process at startup.
 * No changes to installed drivers, files, or other processes.
 */
#ifndef _WIN64
#error Test requires Windows x64
#endif
#include <MinHook.h>
#include "slot.c"
#include <shellapi.h>

static __typeof__(&cuMemAlloc_v2) original_alloc;
static __typeof__(&cuMemFree_v2) original_free;
static __typeof__(&cuLaunchKernel) original_launch;

/* A diagnostic-only policy. No model launches, allocations or scheduling.
 * Lower the free estimate without ever changing the total or increasing it. */
static CUresult CUDAAPI device_info(size_t *available, size_t *total) {
    CUresult rc = real_cuMemGetInfo_v2(available, total);
    if (rc == CUDA_SUCCESS && available && total) {
        size_t before = *available;
        if (before > 4096 * MIB) *available = 4096 * MIB;
        fprintf(stderr, "nvsb devices %zu %zu %zu\n", before, *available, *total);
    }
    return rc;
}

static int python_fixture(void) {
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) return 0;
    int match = 0;
    if ((argc == 5 || argc == 7) && !wcscmp(argv[1], L"-B") &&
        !wcscmp(argv[3], L"--rounds")) {
        const wchar_t *file = wcsrchr(argv[2], L'\\');
        file = file ? file + 1 : argv[2];
        match = (argc == 5 && !wcscmp(file, L"driver_client.py")) ||
                (argc == 7 && !wcscmp(file, L"multi_client.py") &&
                 !wcscmp(argv[5], L"--first-mib"));
    }
    LocalFree(argv);
    return match;
}

static int list_devices_only(void) {
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) return 0;
    int match = argc == 2 && !wcscmp(argv[1], L"--list-devices");
    LocalFree(argv);
    return match;
}

static CUresult CUDAAPI observe_alloc(CUdeviceptr *ptr, size_t size) {
    CUresult rc = original_alloc(ptr, size);
    fprintf(stderr, "nvsb alloc %zu %d\n", size, rc);
    return rc;
}

static CUresult CUDAAPI observe_free(CUdeviceptr ptr) {
    CUresult rc = original_free(ptr);
    fprintf(stderr, "nvsb free %d\n", rc);
    return rc;
}

/* Only the SDK's single-threaded vectorAdd run uses this path. The two
 * input vectors have been uploaded. Drain, park the arena, then call the
 * driver's original launch with every parameter unchanged after restoration. */
static CUresult CUDAAPI vector_launch(CUfunction f, unsigned gx, unsigned gy, unsigned gz,
                                      unsigned bx, unsigned by, unsigned bz, unsigned smem,
                                      CUstream stream, void **params, void **extra) {
    if (!resident) return CUDA_ERROR_INVALID_VALUE;
    CHECK(cuCtxSynchronize());
    return original_launch(f, gx, gy, gz, bx, by, bz, smem, stream, params, extra);
}

static void checked(MH_STATUS status, const char *name) {
    if (status != MH_OK) fail(name, status);
}

/* Get the actual ABI used by the runtime. The Windows DLL's exported
 * function can be a different forwarding stub. Use the prototype versions
 * in cudaTypedefs.h, not the version of the installed CUDA toolkit. */
static void *entry(const char *name, int version) {
    __typeof__(&cuGetProcAddress) query =
        (__typeof__(&cuGetProcAddress))LOOKUP("cuGetProcAddress_v2");
    CUdriverProcAddressQueryResult status;
    void *target = NULL;
    if (!query) fail("cuGetProcAddress_v2", -1);
    CHECK(query(name, &target, version, CU_GET_PROC_ADDRESS_LEGACY_STREAM, &status));
    if (status != CU_GET_PROC_ADDRESS_SUCCESS || !target) fail(name, status);
    return target;
}

__declspec(dllexport) int InitializeInjection(void) {
    static int active;
    if (active) return 1;
    const char *mode = getenv("NVSB_TEST");
    wchar_t path[32768];
    DWORD length = GetModuleFileNameW(NULL, path, 32768);
    if (!mode || !length || length >= 32768) return 0;
    const wchar_t *base = wcsrchr(path, L'\\');
    base = base ? base + 1 : path;
    const int python = !_wcsicmp(base, L"python.exe") && python_fixture();
    const int vector = !_wcsicmp(base, L"vectorAdd.exe");
    const int fixture = python && !strcmp(mode, "fixture");
    const int observe = vector && !strcmp(mode, "observe");
    const int stock = vector && !strcmp(mode, "stock");
    const int devices = !_wcsicmp(base, L"llama-server.exe") &&
                        !strcmp(mode, "devices") && list_devices_only();
    if (!fixture && !observe && !stock && !devices) return 0;

    init();
    checked(MH_Initialize(), "MinHook initialization");
    if (devices) {
        checked(MH_CreateHook(entry("cuMemGetInfo", 3020), (void *)device_info,
                              (void **)&real_cuMemGetInfo_v2), "device info only");
        checked(MH_EnableHook(MH_ALL_HOOKS), "enable device diagnostic");
        active = 1;
        return 1;
    }
    __typeof__(original_alloc) alloc = observe ? observe_alloc : cuMemAlloc_v2;
    __typeof__(original_free) release = observe ? observe_free : cuMemFree_v2;
    checked(MH_CreateHook(entry("cuMemAlloc", 3020), (void *)alloc,
                          (void **)&original_alloc), "cuMemAlloc_v2");
    checked(MH_CreateHook(entry("cuMemFree", 3020), (void *)release,
                          (void **)&original_free), "cuMemFree_v2");
    if (fixture) {
        checked(MH_CreateHook(entry("cuCtxSynchronize", 2000), (void *)cuCtxSynchronize,
                              (void **)&real_cuCtxSynchronize), "cuCtxSynchronize");
        checked(MH_CreateHook(entry("cuMemGetInfo", 3020), (void *)cuMemGetInfo_v2,
                              (void **)&real_cuMemGetInfo_v2), "cuMemGetInfo_v2");
    }
    if (stock) {
        event_pipe = stderr;
        checked(MH_CreateHook(entry("cuLaunchKernel", 4000), (void *)vector_launch,
                              (void **)&original_launch), "cuLaunchKernel");
    }
    checked(MH_EnableHook(MH_ALL_HOOKS), "enable CUDA test");
    active = 1;
    return 1;
}
