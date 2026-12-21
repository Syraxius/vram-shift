/*
 * Experimental interposer for a single thread, context and 8 MiB arena.
 * Every live suballocation is owned by the Lean scheduler. The native side
 * holds only a virtual base, remaining budget and current grant number.
 * stdin/stdout are the fixture's private, inherited control pipes.
 */
#include <cuda.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#define EXPORT   /* Zig MinGW exports non-static symbols by default. */
static HMODULE driver;
#define LOOKUP(name) ((void *)GetProcAddress(driver, name))
#else
#include <dlfcn.h>
#define EXPORT __attribute__((visibility("default")))
static void *driver;
#define LOOKUP(name) dlsym(driver, name)
#endif

#define MIB ((size_t)1024 * 1024)
#define LIMIT (8 * MIB)
#define API_LIST(X) \
    X(cuCtxSynchronize) X(cuMemGetInfo_v2) X(cuMemGetAllocationGranularity) \
    X(cuMemAddressReserve) X(cuMemAddressFree) X(cuMemCreate) X(cuMemRelease) \
    X(cuMemMap) X(cuMemUnmap) X(cuMemSetAccess) X(cuMemcpyDtoH_v2) X(cuMemcpyHtoD_v2)
#define DECLARE(name) static __typeof__(&name) real_##name;
API_LIST(DECLARE)

/* Never acknowledge release after an error. The supervisor aborts the run
 * and reaps both children. This is deliberately confined to test processes. */
static _Noreturn void fail(const char *op, int rc) {
    fprintf(stderr, "slot failure in %s (%d)\n", op, rc);
    fflush(stderr);
    _Exit(70);
}

#define CHECK(op) do { CUresult r_ = (op); if (r_ != CUDA_SUCCESS) fail(#op, r_); } while (0)

static void init(void) {
    if (driver) return;
#ifdef _WIN32
    driver = GetModuleHandleA("nvcuda.dll"); /* already loaded by the fixture */
#else
    driver = dlopen("libcuda.so.1", RTLD_NOW | RTLD_LOCAL);
#endif
    if (!driver) fail("driver handle", -1);
#define LOAD(name) real_##name = (__typeof__(&name))LOOKUP(#name); if (!real_##name) fail(#name, -1);
    API_LIST(LOAD)
#undef LOAD
}

/* The stock SDK application owns stdout. Only its test tool uses stderr
 * for checkpoint events. Earlier clients retain the stdout protocol. */
static FILE *event_pipe;
static FILE *events(void) { return event_pipe ? event_pipe : stdout; }

static CUdeviceptr address;
static size_t length;
static size_t remaining = LIMIT;
static unsigned long long epoch;
static void *host;
static int resident;
static const CUmemAllocationProp prop = {
    .type = CU_MEM_ALLOCATION_TYPE_PINNED,
    .location = { .type = CU_MEM_LOCATION_TYPE_DEVICE, .id = 0 }
};

/* The control protocol carries only canonical unsigned decimal numbers. */
static unsigned long long number(const char **cursor, char separator) {
    const char *start = *cursor;
    char *end;
    if (*start < '0' || *start > '9') fail("expected number", -1);
    errno = 0;
    unsigned long long n = strtoull(start, &end, 10);
    if (errno || *end != separator || (*start == '0' && end > start + 1) ||
        (separator == '\n' && end[1] != '\0')) fail("invalid number", -1);
    *cursor = end + 1;
    return n;
}

static void attach(int restore) {
    char line[96];
    if (resident || !fgets(line, sizeof line, stdin) || strncmp(line, "go ", 3))
        fail("grant", -1);
    const char *cursor = line + 3;
    unsigned long long next = number(&cursor, '\n');
    if (next <= epoch) fail("stale grant", -1);
    epoch = next;
    CUmemGenericAllocationHandle handle;
    const CUmemAccessDesc access = {
        .location = prop.location, .flags = CU_MEM_ACCESS_FLAGS_PROT_READWRITE
    };
    CHECK(real_cuMemCreate(&handle, length, &prop, 0));
    CHECK(real_cuMemMap(address, length, 0, handle, 0));
    /* The mapping now holds the only reference to the physical allocation. */
    CHECK(real_cuMemRelease(handle));
    CHECK(real_cuMemSetAccess(address, length, &access, 1));
    if (restore) {
        CHECK(real_cuMemcpyHtoD_v2(address, host, length));
        CHECK(real_cuCtxSynchronize());
    }
    resident = 1;
}

static void detach(void) {
    if (!resident) fail("detaching an idle slot", -1);
    CHECK(real_cuCtxSynchronize());
    CHECK(real_cuMemUnmap(address, length));
    resident = 0;
}

EXPORT CUresult CUDAAPI cuMemGetInfo_v2(size_t *free_bytes, size_t *total) {
    if (!free_bytes || !total) return CUDA_ERROR_INVALID_VALUE;
    init();
    size_t actual_free, actual_total;
    CUresult result = real_cuMemGetInfo_v2(&actual_free, &actual_total);
    if (result != CUDA_SUCCESS) return result;
    *total = LIMIT;
    *free_bytes = remaining;
    return CUDA_SUCCESS;
}

static CUresult begin_arena(void) {
    size_t gran;
    CHECK(real_cuMemGetAllocationGranularity(&gran, &prop, CU_MEM_ALLOC_GRANULARITY_MINIMUM));
    if (!gran || LIMIT % gran) return CUDA_ERROR_NOT_SUPPORTED;
    host = malloc(LIMIT);
    if (!host) return CUDA_ERROR_OUT_OF_MEMORY;
    CUresult rc = real_cuMemAddressReserve(&address, LIMIT, 0, 0, 0);
    if (rc != CUDA_SUCCESS) {
        free(host);
        host = NULL;
        return rc;
    }
    length = LIMIT;
    fprintf(events(), "ready %llu %zu\n", (unsigned long long)address, length);
    fflush(events());
    attach(0);
    return CUDA_SUCCESS;
}

/* Requests are synchronous on this fixture's private pipes. A failed
 * transport can never be treated as a successful checkpoint. */
static int ask(const char *operation, size_t value, char *reply, int capacity) {
    fprintf(events(), "%s %llu %zu\n", operation, epoch, value);
    fflush(events());
    if (!fgets(reply, capacity, stdin) || !strchr(reply, '\n')) fail(operation, -1);
    return strcmp(reply, "denied\n") != 0;
}

EXPORT CUresult CUDAAPI cuMemAlloc_v2(CUdeviceptr *ptr, size_t size) {
    if (!ptr || !size) return CUDA_ERROR_INVALID_VALUE;
    if (size > remaining) return CUDA_ERROR_OUT_OF_MEMORY;
    init();
    if (!host) {
        CUresult rc = begin_arena();
        if (rc != CUDA_SUCCESS) return rc;
    }
    char reply[96];
    if (!ask("alloc", size, reply, sizeof reply)) return CUDA_ERROR_OUT_OF_MEMORY;
    if (strncmp(reply, "allocated ", 10)) fail("allocation reply", -1);
    const char *cursor = reply + 10;
    size_t offset = number(&cursor, ' ');
    size_t left = number(&cursor, '\n');
    size_t charged = (size + 255) & ~(size_t)255;
    if (offset % 256 || offset > LIMIT - charged || left != remaining - charged)
        fail("invalid allocation response", -1);
    *ptr = address + offset;
    remaining = left;
    return CUDA_SUCCESS;
}

EXPORT CUresult CUDAAPI cuCtxSynchronize(void) {
    init();
    if (!resident) return real_cuCtxSynchronize();
    CHECK(real_cuCtxSynchronize());
    CHECK(real_cuMemcpyDtoH_v2(host, address, length));
    detach();
    fprintf(events(), "saved %llu %llu %zu\n", epoch, (unsigned long long)address, length);
    fflush(events());
    attach(1);
    return CUDA_SUCCESS;
}

EXPORT CUresult CUDAAPI cuMemFree_v2(CUdeviceptr ptr) {
    if (!resident || ptr < address || ptr - address >= length)
        return CUDA_ERROR_INVALID_VALUE;
    /* Never return space to the allocator while a kernel can still use it. */
    CHECK(real_cuCtxSynchronize());
    char reply[96];
    if (!ask("free", ptr - address, reply, sizeof reply)) return CUDA_ERROR_INVALID_VALUE;
    if (strncmp(reply, "released ", 9)) fail("release reply", -1);
    const char *cursor = reply + 9;
    size_t left = number(&cursor, '\n');
    if (left <= remaining || left > LIMIT || left % 256)
        fail("invalid release response", -1);
    remaining = left;
    if (remaining < LIMIT) return CUDA_SUCCESS;
    detach();
    CHECK(real_cuMemAddressFree(address, length));
    free(host);
    host = NULL;
    address = 0;
    length = 0;
    fprintf(events(), "freed %llu\n", epoch);
    fflush(events());
    return CUDA_SUCCESS;
}
