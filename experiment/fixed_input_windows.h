/* Lab build only. This worker is for a private, single-client benchmark
 * with fixed mapped input until the final explicit release. No changes to
 * application pointers, streams, copy calls or destination placement. */
#define PSAPI_VERSION 2
#include <psapi.h>
#include "fixed_input.h"

typedef CUresult (CUDAAPI *InputPin)(void *, size_t, unsigned);
typedef CUresult (CUDAAPI *InputUnpin)(void *);
typedef CUresult (CUDAAPI *InputAttr)(int *, CUdevice_attribute, CUdevice);
static struct {
    int checked, finished;
    unsigned probes;
    uint64_t bytes, observed, queries;
    CUcontext owner;
    void *view;
    InputUnpin unpin;
    wchar_t path[2048];
} fixed;

static int fixed_load(void) {
    if (!fixed.checked) {
        fixed.checked = 1;
        char size[32];
        if (!SETTING("fixed-size", size) || !*size || strspn(size, "0123456789") != strlen(size))
            return 0;
        AutoFile file = open_auto_file(L"fixed-view", 0);
        if (!FILE_OK(file)) return 0;
        DWORD n = 0;
        int ok = ReadFile(file, fixed.path, sizeof(fixed.path), &n, NULL);
        CloseHandle(file);
        if (!ok || !n || n >= sizeof(fixed.path) || n % sizeof(wchar_t) ||
            wcslen(fixed.path) != n / sizeof(wchar_t)) return 0;
        fixed.bytes = strtoull(size, NULL, 10);
    }
    return fixed.bytes != 0;
}

/* Called only under capture_guard with the enclosing upload counted as
 * an active call. QueryWorkingSetEx is a cheap filter, never authority. */
static void fixed_probe(const void *p, size_t length) {
    if (fixed.finished || fixed.view || captures || incompatible || !fixed_load()) return;
    if (fixed.observed == UINT64_MAX || !fixed_inspect(++fixed.observed)) return;
    PSAPI_WORKING_SET_EX_INFORMATION page = {0};
    page.VirtualAddress = (void *)p;
    if (!QueryWorkingSetEx(GetCurrentProcess(), &page, sizeof(page))) return;
    ++fixed.queries;
    if (!page.VirtualAttributes.Valid || !page.VirtualAttributes.Shared ||
        page.VirtualAttributes.Win32Protection != PAGE_READONLY) return;
    if (++fixed.probes >= 16) fixed.finished = 1;
    wchar_t name[2048];
    DWORD n = GetMappedFileNameW(GetCurrentProcess(), (void *)p, name, 2048);
    if (!n || n >= 2048 || n != wcslen(fixed.path) || memcmp(name, fixed.path, n * sizeof(wchar_t))) return;
    fixed.finished = 1;
    MEMORY_BASIC_INFORMATION part, full, next;
    MEMORYSTATUSEX mem = {.dwLength = sizeof(mem)};
    if (!VirtualQuery(p, &part, sizeof(part)) || !part.AllocationBase ||
        !VirtualQuery(part.AllocationBase, &full, sizeof(full)) ||
        full.AllocationBase != part.AllocationBase || full.Type != MEM_MAPPED ||
        full.State != MEM_COMMIT || full.Protect != PAGE_READONLY ||
        !GlobalMemoryStatusEx(&mem) ||
        !fixed_interval(fixed.bytes, full.RegionSize, (uintptr_t)full.BaseAddress,
                        (uintptr_t)full.AllocationBase, (uintptr_t)p, length,
                        mem.ullAvailPhys, mem.ullAvailPageFile) ||
        !VirtualQuery((void *)((uintptr_t)full.BaseAddress + full.RegionSize), &next, sizeof(next)) ||
        next.AllocationBase == full.AllocationBase) return;
    HMODULE lib = GetModuleHandleW(L"nvcuda.dll");
    InputPin pin = (InputPin)(void *)GetProcAddress(lib, "cuMemHostRegister_v2");
    fixed.unpin = (InputUnpin)(void *)GetProcAddress(lib, "cuMemHostUnregister");
    InputAttr attr = (InputAttr)(void *)GetProcAddress(lib, "cuDeviceGetAttribute");
    int supported = 0;
    if (!pin || !fixed.unpin || !attr || real_CtxGetCurrent(&fixed.owner) || !fixed.owner ||
        attr(&supported, CU_DEVICE_ATTRIBUTE_READ_ONLY_HOST_REGISTER_SUPPORTED, 0) || !supported)
        return;
    if (pin(full.BaseAddress, full.RegionSize, CU_MEMHOSTREGISTER_READ_ONLY) == CUDA_SUCCESS) {
        fixed.view = full.BaseAddress;
        fprintf(stderr, "VRAMSHIFT_FIXED registered %zu\n", full.RegionSize);
        fflush(stderr);
    }
}

static void fixed_upload(const void *p, size_t length) {
    if (automatic && p && length >= (512u << 10) && length <= (8u << 20) &&
        TryAcquireSRWLockExclusive(&capture_guard)) {
        fixed_probe(p, length);
        ReleaseSRWLockExclusive(&capture_guard);
    }
}

/* The owner requests release only after the last reply. No new requests
 * may arrive. Keep the view registered on a drain or push failure. */
static void fixed_release(void) {
    if (!TryAcquireSRWLockExclusive(&gate)) return;
    if (!calls && !captures && running) {
        /* A negative control needs successful inspections and no candidate.
         * Never confuse a rejected registration or a failed release with it. */
        int bypass = !fixed.view && !fixed.finished && !fixed.probes &&
            fixed.observed && fixed.queries == fixed_queries(fixed.observed);
        char finish[8];
        int done = (bypass || fixed.view) && SETTING("fixed-end", finish) && !strcmp(finish, "done");
        if (done && bypass) {
            fixed.finished = 1;
            fprintf(stderr, "VRAMSHIFT_FIXED bypass %llu %llu\n",
                    (unsigned long long)fixed.observed, (unsigned long long)fixed.queries);
            fflush(stderr);
        } else if (done && fixed.view && real_CtxPushCurrent(fixed.owner) == CUDA_SUCCESS) {
            CUcontext pop = NULL;
            int ok = real_CtxSynchronize() == CUDA_SUCCESS &&
                fixed.unpin(fixed.view) == CUDA_SUCCESS;
            if (ok) fixed.view = NULL;
            if (real_CtxPopCurrent(&pop) == CUDA_SUCCESS && pop == fixed.owner && ok) {
                fprintf(stderr, "VRAMSHIFT_FIXED released\n");
                fflush(stderr);
            }
        }
    }
    ReleaseSRWLockExclusive(&gate);
}
