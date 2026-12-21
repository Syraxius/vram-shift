/* Shared by the live worker, isolated benchmark and CPU fault tests.
 * During restore the control thread keeps the submission gate closed and
 * joins all lane workers before handing control back to the broker.
 * One nonblocking CUDA stream owns both halves of a slot. The device readback
 * follows its upload in the same stream. No slot is reused until its readback
 * has completed and the CPU has checked all requested bytes. */
#include <emmintrin.h>
#define TRANSFER_SLOTS 4
#define DEFAULT_CHUNK ((size_t)4 << 20)
typedef struct {
    CUstream stream;
    unsigned char *upload, *readback, *host;
    size_t size;
} TransferSlot;

typedef struct {
    TransferSlot slots[TRANSFER_SLOTS];
    size_t chunk;
    int fallback;
} TransferPool;

static TransferPool pool;
static size_t chunk_bytes = DEFAULT_CHUNK;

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

static void pool_destroy(void) {
    for (size_t i = 0; i < TRANSFER_SLOTS; ++i) {
        TransferSlot *slot = &pool.slots[i];
        if (slot->size) fault("busy-slot", -1);
        if (slot->stream) CUDA(real_StreamDestroy(slot->stream));
        if (slot->upload) CUDA(real_MemFreeHost(slot->upload));
        if (slot->readback) CUDA(real_MemFreeHost(slot->readback));
    }
    memset(&pool, 0, sizeof pool);
}

static int pool_init(void) {
    if (pool.chunk) return 1;
    if (pool.fallback) return 0;
    for (size_t i = 0; i < TRANSFER_SLOTS; ++i) {
        TransferSlot *slot = &pool.slots[i];
        /* Failure may leave a CUDA out-parameter unspecified. Only publish
           successful allocations to the partial-pool cleanup path. */
        CUstream stream;
        void *buffer;
        CUresult rc = real_StreamCreate(&stream, CU_STREAM_NON_BLOCKING);
        if (rc == CUDA_SUCCESS) {
            slot->stream = stream;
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

static void complete(TransferSlot *slot) {
    if (!slot->size) return;
    CUDA(real_StreamSynchronize(slot->stream));
    if (!equal_bytes(slot->host, slot->readback, slot->size))
        fault("restore-compare", -1);
    slot->size = 0;
}

/* Copy out through the same bounded streams. A lane touches only its own
 * chunks. Delay the pageable CPU copy until the DtoH event has completed. */
static void finish_save(TransferSlot *s, int direct) {
    if (!s->size) return;
    CUDA(real_StreamSynchronize(s->stream));
    if (!direct) memcpy(s->host, s->readback, s->size);
    s->size = 0;
}

static void save_lane(size_t lane) {
    TransferSlot *s = &pool.slots[lane];
    int direct = 0;
    size_t ordinal = 0;
    for (size_t i = 0; i < count; ++i) {
        const Block *b = blocks + i;
        if (b->skip) continue;
        for (size_t off = 0; off < b->request; off += pool.chunk) {
            if (ordinal++ % TRANSFER_SLOTS != lane) continue;
            size_t n = b->request - off;
            if (n > pool.chunk) n = pool.chunk;
            finish_save(s, direct);
            direct = b->pinned;
            s->host = b->snapshot + off;
            s->size = n;
            CUDA(real_MemcpyDtoHAsync(direct ? s->host : s->readback, b->ptr + off, n, s->stream));
        }
    }
    finish_save(s, direct);
}

/* lane == TRANSFER_SLOTS runs the ring on one CPU thread. Otherwise a
 * worker exclusively owns lane, including its CUDA stream and scratch space. */
static void pipeline(size_t lane) {
    size_t next = 0;
    for (size_t i = 0; i < count; ++i) {
        const Block *b = &blocks[i];
        for (size_t off = 0; off < b->request;) {
            size_t n = b->request - off;
            if (n > pool.chunk) n = pool.chunk;
            size_t index = next;
            next = (next + 1) % TRANSFER_SLOTS;
            if (lane == TRANSFER_SLOTS || index == lane) {
                TransferSlot *slot = &pool.slots[index];
                complete(slot);
                slot->host = b->snapshot + off;
                slot->size = n;
                const void *src = slot->host;
                if (!b->pinned) {
                    memcpy(slot->upload, slot->host, n);
                    src = slot->upload;
                }
                CUDA(real_MemcpyHtoDAsync(b->ptr + off, src, n, slot->stream));
                CUDA(real_MemcpyDtoHAsync(slot->readback, b->ptr + off, n, slot->stream));
                CUresult rc = real_StreamQuery(slot->stream);
                if (rc != CUDA_SUCCESS && rc != CUDA_ERROR_NOT_READY) fault("transfer-query", rc);
            }
            off += n;
        }
    }
    if (lane == TRANSFER_SLOTS) {
        for (size_t i = 0; i < TRANSFER_SLOTS; ++i)
            complete(&pool.slots[(next + i) % TRANSFER_SLOTS]);
    } else complete(&pool.slots[lane]);
}

/* Used on scratch-allocation pressure, and as an exact baseline. */
static void verify_serial(int vectorize) {
    const size_t chunk = 1 << 20;
    unsigned char *scratch = malloc(chunk);
    if (!scratch) fault("scratch", -1);
    for (size_t i = 0; i < count; i++) {
        Block *b = &blocks[i];
        for (size_t off = 0; off < b->request; off += chunk) {
            size_t n = b->request - off;
            if (n > chunk) n = chunk;
            CUDA(real_MemcpyDtoH(scratch, b->ptr + off, n));
            if (vectorize ? !equal_bytes(scratch, b->snapshot + off, n) :
                            memcmp(scratch, b->snapshot + off, n) != 0)
                fault("restore-compare", -1);
        }
    }
    free(scratch);
}
