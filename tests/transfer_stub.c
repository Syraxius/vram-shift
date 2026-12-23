/* Mock CUDA stream completion. Copies stay pending until synchronization so
 * a premature read, overwrite or last-slot omission is observable. */
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#undef NDEBUG
#include <assert.h>
#include <setjmp.h>

enum { CUDA_SUCCESS, CUDA_ERROR_OUT_OF_MEMORY, CU_STREAM_NON_BLOCKING, CUDA_ERROR_NOT_READY };
typedef int CUresult;
typedef uintptr_t CUdeviceptr;
typedef struct {
    void *upload_dst, *readback_dst;
    const void *upload_src, *readback_src;
    size_t upload_n, readback_n;
} *CUstream;
typedef struct {
    CUdeviceptr ptr;
    size_t request;
    unsigned char *snapshot;
    int pinned, skip;
} Block;

static Block blocks[13];
static size_t count, resources, calls, oom_at, readbacks, corrupt;
static int persistent;
static jmp_buf failure;
static void fault(const char *operation, int code) {
    if (!strcmp(operation, "restore-compare") && code == -1) longjmp(failure, 1);
    abort();
}
#define CUDA(expr) assert((expr) == CUDA_SUCCESS)
static CUresult real_StreamCreate(CUstream *s, int flags) {
    assert(flags == CU_STREAM_NON_BLOCKING);
    if (++calls == oom_at) { *s = (CUstream)(uintptr_t)1; return CUDA_ERROR_OUT_OF_MEMORY; }
    *s = calloc(1, sizeof **s);
    resources++;
    return CUDA_SUCCESS;
}
static CUresult real_StreamDestroy(CUstream s) {
    assert(!s->upload_n && !s->readback_n);
    free(s); resources--;
    return CUDA_SUCCESS;
}
static CUresult real_MemAllocHost(void **p, size_t n) {
    if (++calls == oom_at) { *p = (void *)(uintptr_t)1; return CUDA_ERROR_OUT_OF_MEMORY; }
    *p = malloc(n);
    resources++;
    return CUDA_SUCCESS;
}
static CUresult real_MemFreeHost(void *p) {
    free(p); resources--;
    return CUDA_SUCCESS;
}
static CUresult real_MemcpyHtoDAsync(CUdeviceptr dst, const void *src, size_t n, CUstream s) {
    assert(n && !s->readback_n && !s->upload_n);
    s->upload_dst = (void *)dst; s->upload_src = src; s->upload_n = n;
    return CUDA_SUCCESS;
}
static CUresult real_MemcpyDtoHAsync(void *dst, CUdeviceptr src, size_t n, CUstream s) {
    assert(n && !s->readback_n);
    s->readback_dst = dst; s->readback_src = (const void *)src; s->readback_n = n;
    return CUDA_SUCCESS;
}
static CUresult real_StreamQuery(CUstream s) {
    assert(s->readback_n);
    return CUDA_ERROR_NOT_READY;
}
static CUresult real_StreamSynchronize(CUstream s) {
    assert(s->readback_n);
    if (s->upload_n) {
        assert(s->readback_src == s->upload_dst && s->upload_n == s->readback_n);
        memcpy(s->upload_dst, s->upload_src, s->upload_n);
    }
    memcpy(s->readback_dst, s->readback_src, s->readback_n);
    if (++readbacks == corrupt || (persistent && readbacks > corrupt)) ((unsigned char *)s->readback_dst)[s->readback_n-1] ^= 1;
    memset(s, 0, sizeof *s);
    return CUDA_SUCCESS;
}
static CUresult real_MemcpyDtoH(void *dst, CUdeviceptr src, size_t n) {
    memcpy(dst, (const void *)src, n);
    return CUDA_SUCCESS;
}
static CUresult real_MemcpyHtoD(CUdeviceptr dst, const void *src, size_t n) {
    memcpy((void *)dst, src, n);
    return CUDA_SUCCESS;
}
#include "../experiment/transfer.h"

static void exercise(size_t size, size_t width) {
    count = size;
    chunk_bytes = width;
    assert(pool_init());
    for (size_t i = 0; i < count; ++i) {
        Block *b = &blocks[i];
        b->request = i == 0 ? 1 : (i * 101 + width - 1);
        b->snapshot = calloc(1, b->request);
        b->pinned = i % 2;
        unsigned char *d = malloc(b->request);
        b->ptr = (uintptr_t)d;
        for (size_t j = 0; j < b->request; ++j) d[j] = (unsigned char)(j + i + 17);
    }
    for (size_t i = 0; i < TRANSFER_SLOTS; ++i) save_lane(i);
    if (count) {
        blocks[0].skip = 1;
        unsigned char expected = blocks[0].snapshot[0];
        *(unsigned char *)blocks[0].ptr = 0;
        for (size_t i = 0; i < TRANSFER_SLOTS; ++i) save_lane(i);
        assert(blocks[0].snapshot[0] == expected);
        *(unsigned char *)blocks[0].ptr = expected;
        blocks[0].skip = 0;
    }
    for (size_t i = 0; i < count; ++i) {
        Block *b = &blocks[i];
        assert(!memcmp((void *)b->ptr, b->snapshot, b->request));
        memset((void *)b->ptr, 0, b->request);
    }
    size_t staged = prepare_uploads();
    assert(!count || staged > 0);
    assert(staged <= width * pool.width);
    pipeline(TRANSFER_SLOTS);
    for (size_t i = 0; i < pool.width; ++i) assert(!pool.slots[i].prepared);
    verify_serial(1);
    /* A reordered dependency must never reuse an unrelated staged tile. */
    if (count >= 3) {
        prepare_uploads();
        Block swap = blocks[0];
        blocks[0] = blocks[2];
        blocks[2] = swap;
        pipeline_range(TRANSFER_SLOTS, 0, 1);
        pipeline_range(TRANSFER_SLOTS, 1, count);
        discard_prepared();
        verify_serial(1);
    }
    for (size_t i = 0; i < count; ++i) memset((void *)blocks[i].ptr, 0, blocks[i].request);
    size_t before = readbacks;
    for (size_t i = TRANSFER_SLOTS; i > 0; --i) pipeline(i - 1);
    size_t chunks = 0;
    for (size_t i = 0; i < count; ++i) chunks += (blocks[i].request + width - 1) / width;
    assert(readbacks - before == chunks);
    verify_serial(0);
    for (size_t i = 0; i < count; ++i) {
        free((void *)blocks[i].ptr);
        free(blocks[i].snapshot);
    }
    pool_destroy();
    assert(!resources);
}

int main(void) {
    /* Exercise the non-temporal prefix and every scalar tail. */
    static _Alignas(16) unsigned char src[65800], dst[65800];
    for (size_t i = 0; i < sizeof src; ++i) src[i] = (unsigned char)(i * 17 + 9);
    for (size_t n = 65535; n < 65664; ++n) {
        memset(dst, 0xa5, sizeof dst);
        stage_bytes(dst, src+1, n);
        assert(!memcmp(dst, src+1, n) && dst[n] == 0xa5);
        stage_bytes(dst+1, src, n);
        assert(!memcmp(dst+1, src, n) && dst[n+1] == 0xa5);
    }
    prefetch_banks = 1;
    chunk_bytes = 65537;
    for (oom_at = 1; oom_at <= MAX_SLOTS + 1; ++oom_at) {
        calls = 0;
        if (oom_at == 1) {
            assert(pool_create(1) && !pool.arena && resources == 3 * MAX_SLOTS);
        } else {
            assert(!pool_create(1) && !resources && !pool.chunk);
        }
        pool_destroy();
        assert(!resources);
    }
    oom_at = 0;
    assert(pool_create(1) && pool.arena && resources == MAX_SLOTS + 1);
    exercise(13, 65537);
    assert(!resources);
    exercise(13, 65537);
    prefetch_banks = 0;
    for (double_buffer = 0; double_buffer <= 1; ++double_buffer) {
        for (oom_at = 1; oom_at <= 3u * TRANSFER_SLOTS * (1 + double_buffer); ++oom_at) {
            calls = 0;
            assert(!pool_init() && !resources && !pool.chunk);
            assert(!pool_init() && calls == oom_at);
            pool_destroy();
        }
        oom_at = 0;
        for (size_t n = 0; n <= 13; ++n) {
            exercise(n, 65);
            exercise(n, 256);
        }
        exercise(5, (1 << 20) + 31);
    }
    double_buffer = 1;
    unsigned char a[400] = {0}, b[400] = {0};
    for (size_t n = 1; n < 390; n++) {
        assert(equal_bytes(a+1, b+3, n));
        for (size_t j = 0; j < n; ++j) {
            b[3+j] = 1;
            assert(!equal_bytes(a+1, b+3, n));
            b[3+j] = 0;
        }
    }
    count = 1;
    chunk_bytes = 65;
    blocks[0] = (Block){(uintptr_t)a, 399, b, 0, 0};
    assert(pool_init());
    corrupt = readbacks + 7; /* last chunk of the final partial ring */
    pipeline(TRANSFER_SLOTS);
    assert(readbacks == corrupt + 1 && !memcmp(a,b,399));
    corrupt = readbacks + 7;
    persistent = 1;
    if (!setjmp(failure)) {
        pipeline(TRANSFER_SLOTS);
        abort();
    }
    puts("PASS transfer ring, tail, OOM fallback and corrupted final byte");
    return 0;
}
