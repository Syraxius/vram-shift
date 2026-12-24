/* Shared by the live worker, isolated benchmark and CPU fault tests.
 * During restore the control thread keeps the submission gate closed and
 * joins all lane workers before handing control back to the broker.
 * One nonblocking CUDA stream owns both halves of a slot. Exact mode
 * compares a complete readback before slot reuse. GPU-check mode waits
 * for upload completion here and verifies the full range before admission. */
#include <emmintrin.h>
#define TRANSFER_SLOTS 4 /* CPU lanes. A second bank has one stream per slot. */
#define MAX_SLOTS (2 * TRANSFER_SLOTS)
static int double_buffer;
static int prefetch_banks;
#define DEFAULT_CHUNK ((size_t)4 << 20)
typedef struct {
    CUstream stream;
    CUdeviceptr destination;
    unsigned char *upload, *readback, *host;
    size_t size;
    /* Prepared bytes belong to this exact parked snapshot, once only. */
    const unsigned char *prepared;
    size_t prepared_size;
#ifdef NVSB_APP
    int fingerprint, compare_old;
    size_t compared, unchanged, zeros;
#endif
} TransferSlot;

typedef struct {
    TransferSlot slots[MAX_SLOTS];
    unsigned char *arena;
    size_t width;
    size_t chunk;
    int fallback;
} TransferPool;

static TransferPool pool;
static size_t chunk_bytes = DEFAULT_CHUNK;
#ifdef NVSB_APP
static int pool_init(void);
static volatile LONG repaired;
/* Written only by the control thread outside the lifetime of copy lanes. */
static int verified_fills;
static void repair_block(const Block *b);
#include "tiles.h"
#include "auto_sparse.h"
#define SNAPSHOT_AT(b, off) shadow_at(b, off)
#else
#define SNAPSHOT_AT(b, off) ((b)->snapshot + (off))
#endif

static int equal_bytes(const unsigned char *a, const unsigned char *b, size_t n) {
    /* Avoid a byte-at-a-time C runtime comparison on Windows. Never overread
       the last partial vector. SSE2 is available on every x86-64 target. */
    while (n >= 64) {
        __m128i same = _mm_set1_epi8(-1);
        for (int k = 0; k < 64; k += 16) {
            __m128i x = _mm_loadu_si128((const __m128i *)(a + k));
            __m128i y = _mm_loadu_si128((const __m128i *)(b + k));
            same = _mm_and_si128(same, _mm_cmpeq_epi8(x, y));
        }
        if (_mm_movemask_epi8(same) != 65535) return 0;
        a += 64; b += 64; n -= 64;
    }
    return n == 0 || !memcmp(a, b, n);
}

#ifdef NVSB_APP
#include "file_backing.h"

/* A scan mismatch is recoverable only from an intact local snapshot.
 * The caller also repeats the original GPU check before publication. */
static void repair_block(const Block *b) {
    if (!b->valid || !b->snapshot || b->remote) fault("restore-fingerprint", -1);
    unsigned char *scratch = malloc(TILE_BYTES);
    if (!scratch) fault("scratch", -1);
    for (size_t off = 0; off < b->request; off += TILE_BYTES) {
        if (disk_source(b, off)) fault("restore-fingerprint", -1);
        size_t n = b->request - off;
        if (n > TILE_BYTES) n = TILE_BYTES;
        CUDA(real_MemcpyHtoD(b->ptr + off, b->snapshot + off, n));
        CUDA(real_MemcpyDtoH(scratch, b->ptr + off, n));
        if (!equal_bytes(scratch, b->snapshot + off, n)) fault("restore-compare", -1);
    }
    free(scratch);
    InterlockedExchange(&repaired, 1);
}
#endif

static void pool_destroy(void) {
    for (size_t i = 0; i < pool.width; ++i) {
        TransferSlot *slot = &pool.slots[i];
        if (slot->size) fault("busy-slot", -1);
        if (slot->stream) CUDA(real_StreamDestroy(slot->stream));
        if (!pool.arena && slot->upload) CUDA(real_MemFreeHost(slot->upload));
        if (!pool.arena && slot->readback) CUDA(real_MemFreeHost(slot->readback));
    }
    if (pool.arena) CUDA(real_MemFreeHost(pool.arena));
    memset(&pool, 0, sizeof pool);
}

static int pool_create(int contiguous) {
    if (pool.chunk) return 1;
    if (pool.fallback) return 0;
    pool.width = (double_buffer || prefetch_banks) ? MAX_SLOTS : TRANSFER_SLOTS;
    /* One page-lock operation, disjoint upload and readback slices.
       If a large contiguous allocation fails, try the individual slots. */
    if (contiguous && chunk_bytes && chunk_bytes <= SIZE_MAX / (2 * pool.width)) {
        void *base;
        CUresult rc = real_MemAllocHost(&base, 2 * pool.width * chunk_bytes);
        if (rc == CUDA_SUCCESS) pool.arena = base;
        else if (rc != CUDA_ERROR_OUT_OF_MEMORY) fault("transfer-arena", rc);
    }
    for (size_t i = 0; i < pool.width; ++i) {
        TransferSlot *slot = &pool.slots[i];
        /* Failure may leave a CUDA out-parameter unspecified. Only publish
           successful allocations to the partial-pool cleanup path. */
        CUstream stream;
        void *buffer;
        CUresult rc = real_StreamCreate(&stream, CU_STREAM_NON_BLOCKING);
        if (rc == CUDA_SUCCESS) {
            slot->stream = stream;
            if (pool.arena) {
                slot->upload = pool.arena + 2 * i * chunk_bytes;
                slot->readback = slot->upload + chunk_bytes;
                continue;
            }
            rc = real_MemAllocHost(&buffer, chunk_bytes);
        }
        if (rc == CUDA_SUCCESS) {
            slot->upload = buffer;
            rc = real_MemAllocHost(&buffer, chunk_bytes);
        }
        if (rc == CUDA_SUCCESS) slot->readback = buffer;
        if (rc == CUDA_ERROR_OUT_OF_MEMORY) {
            pool_destroy();
            pool.fallback = 1;
            return 0;
        }
        if (rc != CUDA_SUCCESS) fault("transfer-pool", rc);
    }
    pool.chunk = chunk_bytes;
    return 1;
}

static int pool_init(void) {
#ifdef NVSB_APP
    return pool_create(compact_pages);
#else
    return pool_create(0);
#endif
}

/* Large single-use, aligned writes would otherwise pull the destination
 * into CPU caches before overwriting it. Publish the streamed prefix before
 * handing the slot to the driver or returning it to the controller. */
static void stage_bytes(unsigned char *out, const unsigned char *in, size_t n) {
    if (n >= 65536 && !((uintptr_t)out & 15)) {
        while (n >= 128) {
            for (size_t i = 0; i < 128; i += 16)
                _mm_stream_si128((__m128i *)(out + i), _mm_loadu_si128((const __m128i *)(in + i)));
            out += 128;
            in += 128;
            n -= 128;
        }
        _mm_sfence();
    }
    if (n) memcpy(out, in, n);
}

static void discard_prepared(void) {
    for (size_t lane = 0; lane < pool.width; ++lane)
        pool.slots[lane].prepared = NULL;
}

/* Only while parked. No device access or additional pinned allocation.
   The controller can save the outgoing worker concurrently. */
static inline size_t prepare_uploads(void) {
    discard_prepared();
    if (!pool.chunk) return 0;
    size_t lane = 0, staged = 0;
    for (size_t i = 0; i < count && lane < pool.width; ++i) {
        Block *b = &blocks[i];
        for (size_t off = 0; off < b->request && lane < pool.width; off += pool.chunk) {
            TransferSlot *slot = &pool.slots[lane++];
            if (b->pinned) continue;
#ifdef NVSB_APP
            if (shadow_zero(b, off) || zero_fill(b, off) || disk_source(b, off)) continue;
#endif
            size_t n = b->request - off;
            if (n > pool.chunk) n = pool.chunk;
            slot->prepared = SNAPSHOT_AT(b, off);
            memcpy(slot->upload, slot->prepared, n);
            slot->prepared_size = n;
            staged += n;
        }
    }
    return staged;
}

static void complete(TransferSlot *slot) {
    if (!slot->size) return;
    CUDA(real_StreamSynchronize(slot->stream));
#ifdef NVSB_APP
    if (slot->fingerprint) {
        slot->size = 0;
        return; /* check_tags must succeed before any admission. */
    }
#endif
    if (!equal_bytes(slot->host, slot->readback, slot->size)) {
        /* One ordered recopy after a successful fence. A CUDA error or
         * second mismatch is terminal. Never retry an unknown command. */
        if (slot->upload != slot->host) memcpy(slot->upload, slot->host, slot->size);
        CUDA(real_MemcpyHtoDAsync(slot->destination, slot->upload, slot->size, slot->stream));
        CUDA(real_MemcpyDtoHAsync(slot->readback, slot->destination, slot->size, slot->stream));
        CUDA(real_StreamSynchronize(slot->stream));
        if (!equal_bytes(slot->host, slot->readback, slot->size)) fault("restore-compare", -1);
#ifdef NVSB_APP
        InterlockedExchange(&repaired, 1);
#endif
    }
    slot->size = 0;
}

/* Copy out through the same bounded streams. A lane touches only its own
 * chunks. Delay the pageable CPU copy until the DtoH event has completed. */
static void finish_save(TransferSlot *s, int direct) {
    if (!s->size) return;
    CUDA(real_StreamSynchronize(s->stream));
#ifdef NVSB_APP
    if (inspect_tiles) {
        static const unsigned char zeros[TILE_BYTES];
        if (s->compare_old) {
            s->compared += s->size;
            if (equal_bytes(s->readback, s->host, s->size)) s->unchanged += s->size;
        }
        if (equal_bytes(s->readback, zeros, s->size)) s->zeros += s->size;
    }
#endif
    if (!direct) stage_bytes(s->host, s->readback, s->size);
    s->size = 0;
}

static void save_lane(size_t lane) {
    /* Like upload, rotate through both banks when present. A direct
       transfer can be followed by a staged one, even on the same lane. */
    int pinned[MAX_SLOTS] = {0};
    size_t ordinal = 0;
    size_t first = 0, end = count;
#ifdef NVSB_APP
    first = saving_first;
    end = saving_end;
    for (size_t j = lane; j < pool.width; j += TRANSFER_SLOTS) {
        TransferSlot *s = &pool.slots[j];
        s->compared = s->unchanged = s->zeros = 0;
    }
#endif
    for (size_t i = first; i < end; ++i) {
        const Block *b = blocks + i;
        if (b->skip) continue;
        for (size_t off = 0, n; off < b->request; off += n) {
            n = b->request - off;
            if (n > pool.chunk) n = pool.chunk;
#ifdef NVSB_APP
            if (shadow_zero(b, off) || (b->actions && b->actions[off / TILE_BYTES])) continue;
            n = direct_run(b, off, pool.chunk, 0);
#endif
            size_t index = ordinal++ % pool.width;
            if (index % TRANSFER_SLOTS != lane) continue;
            TransferSlot *s = &pool.slots[index];
            finish_save(s, pinned[index]);
            int direct = b->pinned;
#ifdef NVSB_APP
            s->compare_old = b->valid;
            if (inspect_tiles) direct = 0;
#endif
            pinned[index] = direct;
            s->host = SNAPSHOT_AT(b, off);
            s->size = n;
            CUDA(real_MemcpyDtoHAsync(direct ? s->host : s->readback, b->ptr + off, n, s->stream));
        }
    }
    for (size_t j = lane; j < pool.width; j += TRANSFER_SLOTS)
        finish_save(&pool.slots[j], pinned[j]);
}

/* lane == TRANSFER_SLOTS runs the ring on one CPU thread. Otherwise a
 * worker exclusively owns lane, including its CUDA stream and scratch space. */
static void pipeline_range(size_t lane, size_t first, size_t end) {
    size_t next = 0;
    for (size_t i = first; i < end; ++i) {
        const Block *b = &blocks[i];
#ifdef NVSB_APP
        if (b->remote) continue;
#endif
        for (size_t off = 0; off < b->request;) {
#ifdef NVSB_APP
            size_t n = direct_run(b, off, pool.chunk, 1);
            if (verified_fills && n == TILE_BYTES && shadow_zero(b, off)) {
                off += n;
                continue;
            }
#else
            size_t n = b->request - off;
            if (n > pool.chunk) n = pool.chunk;
#endif
            size_t index = next;
            next = (next + 1) % pool.width;
            if (lane == TRANSFER_SLOTS || index % TRANSFER_SLOTS == lane) {
                TransferSlot *slot = &pool.slots[index];
                complete(slot);
                slot->destination = b->ptr + off;
                slot->host = SNAPSHOT_AT(b, off);
                slot->size = n;
                const void *src = slot->host;
                int fill = 0;
#ifdef NVSB_APP
                fill = shadow_zero(b, off) || zero_fill(b, off);
#endif
#ifdef NVSB_APP
                U64 source = disk_source(b, off);
                if (source) {
                    if (!read_window(source-1, slot->upload)) {
                        InterlockedExchange(&backing.failed, 1);
                        slot->size = 0;
                        slot->prepared = NULL;
                        off += n;
                        continue;
                    }
                    slot->host = slot->upload;
                    src = slot->upload;
                } else
#endif
                if (!b->pinned && !fill) {
                    if (slot->prepared != slot->host || slot->prepared_size != n)
                        stage_bytes(slot->upload, slot->host, n);
                    src = slot->upload;
                }
                slot->prepared = NULL;
#ifdef NVSB_APP
                if (fill) CUDA(real_MemsetD8Async(b->ptr + off, 0, n, slot->stream));
                else
#endif
                    CUDA(real_MemcpyHtoDAsync(b->ptr + off, src, n, slot->stream));
#ifdef NVSB_APP
                slot->fingerprint = gpu_check && b->tags;
                if (!slot->fingerprint)
#endif
                    CUDA(real_MemcpyDtoHAsync(slot->readback, b->ptr + off, n, slot->stream));
                CUresult rc = real_StreamQuery(slot->stream);
                if (rc != CUDA_SUCCESS && rc != CUDA_ERROR_NOT_READY) fault("transfer-query", rc);
            }
            off += n;
        }
    }
    if (lane == TRANSFER_SLOTS) {
        for (size_t i = 0; i < pool.width; ++i)
            complete(&pool.slots[(next + i) % pool.width]);
    } else {
        for (size_t i = lane; i < pool.width; i += TRANSFER_SLOTS)
            complete(&pool.slots[i]);
    }
}

static void pipeline(size_t lane) {
#ifdef NVSB_APP
    pipeline_range(lane, restoring_first, restoring_end);
#else
    pipeline_range(lane, 0, count);
#endif
}

/* Used on scratch-allocation pressure, and as an exact baseline. */
static void verify_serial(int vectorize) {
    const size_t chunk = 1 << 20;
    unsigned char *scratch = malloc(chunk);
    if (!scratch) fault("scratch", -1);
    size_t first = 0;
#ifdef NVSB_APP
    first = restoring_first;
#endif
    for (size_t i = first; i < count; i++) {
        Block *b = &blocks[i];
#ifdef NVSB_APP
        if (b->remote) continue;
#endif
        for (size_t off = 0; off < b->request; off += chunk) {
            size_t n = b->request - off;
            if (n > chunk) n = chunk;
            CUDA(real_MemcpyDtoH(scratch, b->ptr + off, n));
            const unsigned char *expected = SNAPSHOT_AT(b, off);
            if (vectorize ? !equal_bytes(scratch, expected, n) :
                            memcmp(scratch, expected, n) != 0) {
                CUDA(real_MemcpyHtoD(b->ptr + off, expected, n));
                CUDA(real_MemcpyDtoH(scratch, b->ptr + off, n));
                if (!equal_bytes(scratch, expected, n)) fault("restore-compare", -1);
#ifdef NVSB_APP
                InterlockedExchange(&repaired, 1);
#endif
            }
        }
    }
    free(scratch);
}
