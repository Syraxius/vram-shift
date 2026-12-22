/* Multi-device workers use synchronous copies in the allocating context.
 * No staging streams, speculative uploads or byte credits cross devices.
 * Every temporary mapping is rolled back together if any card is full. */
#include "eligible.h"
static int enter_origin(const Block *b) {
    if (!b->origin || real_CtxPushCurrent(b->origin) != CUDA_SUCCESS) return 0;
    CUdevice device;
    if (real_CtxGetDevice(&device) == CUDA_SUCCESS && device == b->device && allowed_device(device))
        return 1;
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    return 0;
}
static void exit_origin(const Block *b) {
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    if (popped != b->origin) fault("allocation-context", -1);
}
static void save_group(void) {
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
        if (!enter_origin(b)) fault("save-device", -1);
        CUDA(real_MemcpyDtoH(b->snapshot, b->ptr, b->request));
        CUDA(real_CtxSynchronize());
        copied_bytes += b->request;
        exit_origin(b);
    }
}
static void unmap_group(size_t mapped) {
    while (mapped) {
        Block *b=&blocks[--mapped];
        if (!enter_origin(b)) fault("unmap-device", -1);
        unmap_checked(b);
        exit_origin(b);
    }
}
static int restore_group(void) {
    size_t mapped = 0;
    while (mapped < count) {
        Block *b = blocks+mapped;
        if (!enter_origin(b)) break;
        CUresult rc = map_block(b);
        exit_origin(b);
        if (rc != CUDA_SUCCESS) break;
        mapped++;
    }
    if (mapped != count) {
        unmap_group(mapped);
        return 0;
    }
    const size_t chunk = 1 << 20;
    unsigned char *scratch = malloc(chunk);
    if (!scratch) {
        unmap_group(mapped);
        return 0;
    }
    size_t checked = 0;
    int valid = 1;
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
        if (!enter_origin(b)) { valid = 0; break; }
        CUDA(real_MemcpyHtoD(b->ptr, b->snapshot, b->request));
        CUDA(real_CtxSynchronize());
        for (size_t off = 0; off < b->request; off += chunk) {
            size_t n = b->request-off < chunk ? b->request-off : chunk;
            CUDA(real_MemcpyDtoH(scratch, b->ptr+off, n));
            if (memcmp(scratch, b->snapshot+off, n)) { valid = 0; break; }
        }
        if (valid) { protect_range(i, i+1); checked++; }
        exit_origin(b);
    }
    free(scratch);
    unsigned index = (mapped == count) + 2u * (checked == count) + 4u * valid;
    if (group_gate[index]) return 1;
    unmap_group(mapped);
    return 0;
}
