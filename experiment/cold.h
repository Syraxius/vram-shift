/* Caller-selected, read-only weights. No automatic host substitution for
 * arbitrary device buffers. The private host address never leaves the DLL.
 * The caller must quiesce all users before freeing a handle. */
#define MAX_COLD 64
#define COLD_LIMIT (256u << 20)
typedef struct { void *host; CUdeviceptr ptr; size_t size; CUcontext owner; } Cold;
static Cold cold[MAX_COLD];

static int cold_present(CUdeviceptr p) {
    for (unsigned i = 0; i < MAX_COLD; ++i)
        if (cold[i].ptr == p && cold[i].owner == context) return 1;
    return 0;
}

__declspec(dllexport) CUresult CUDAAPI VRAMShiftColdV1(CUdeviceptr *ptr, const void *src, size_t n) {
    if (!output) return CUDA_ERROR_NOT_INITIALIZED;
    if (!ptr || !src || !n || n > COLD_LIMIT) return CUDA_ERROR_INVALID_VALUE;
    begin_call(0);
    AcquireSRWLockExclusive(&gate);
    CUcontext ctx = NULL;
    CUresult rc = real_CtxGetCurrent(&ctx);
    unsigned i = 0;
    while (i < MAX_COLD && cold[i].host) ++i;
    if (!rc && (!ctx || gpu_count != 1 || (context && ctx != context))) rc = CUDA_ERROR_INVALID_CONTEXT;
    if (!rc && (i == MAX_COLD || n > COLD_LIMIT - cold_bytes ||
                n > pin_limit - pinned_bytes - cold_bytes)) rc = CUDA_ERROR_OUT_OF_MEMORY;
    void *host = NULL;
    CUdeviceptr address = 0;
    if (!rc) rc = real_MemAllocHost(&host, n);
    if (!rc) {
        typedef CUresult (CUDAAPI *DevicePointer)(CUdeviceptr *, void *, unsigned);
        DevicePointer device_pointer = (DevicePointer)(void *)GetProcAddress(
            GetModuleHandleW(L"nvcuda.dll"), "cuMemHostGetDevicePointer_v2");
        rc = device_pointer ? device_pointer(&address, host, 0) : CUDA_ERROR_NOT_SUPPORTED;
        if (!rc) {
            memcpy(host, src, n);
            cold[i] = (Cold){host, address, n, ctx};
            cold_bytes += n;
            *ptr = address;
        } else CUDA(real_MemFreeHost(host));
    }
    ReleaseSRWLockExclusive(&gate);
    leave();
    return rc;
}

__declspec(dllexport) CUresult CUDAAPI VRAMShiftFreeColdV1(CUdeviceptr ptr) {
    if (!output) return CUDA_ERROR_NOT_INITIALIZED;
    if (!ptr) return CUDA_ERROR_INVALID_VALUE;
    begin_call(0);
    CUcontext ctx = NULL;
    CUresult rc = real_CtxGetCurrent(&ctx);
    if (!rc) rc = real_CtxSynchronize();
    AcquireSRWLockExclusive(&gate);
    if (!rc) {
        rc = CUDA_ERROR_INVALID_VALUE;
        for (unsigned i = 0; i < MAX_COLD; ++i) if (cold[i].ptr == ptr && cold[i].owner == ctx) {
            rc = real_MemFreeHost(cold[i].host);
            if (!rc) {
                cold_bytes -= cold[i].size;
                cold[i] = (Cold){0};
            }
            break;
        }
    }
    ReleaseSRWLockExclusive(&gate);
    leave();
    return rc;
}
