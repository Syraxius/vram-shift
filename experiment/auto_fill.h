/* The caller owns an idle transfer slot until the final fence. A full
 * positive result covers every zero entry of this mapping, never its tail.
 * Any missing vote keeps the ordinary upload and host verification path. */
#pragma once
#define FILL_SEGMENT 65536u
_Static_assert(TILE_BYTES == 32 * FILL_SEGMENT, "fill verification layout");

/* A separate pass serializes fill work before the upload lanes. Only pay
 * for it with at least one complete empty tile per 128 MiB of live bytes.
 * Small or rare holes can still use the normal per-slot fill and readback.
 * Round the threshold up without overflowing at SIZE_MAX. */
static int worth_prefill(const Block *items, size_t n) {
    size_t total = 0, omitted = 0;
    for (size_t i = 0; i < n; ++i) {
        size_t bytes = items[i].request;
        size_t payload = shadow_bytes(items + i);
        if (payload > bytes || bytes > SIZE_MAX - total) return 0;
        total += bytes;
        omitted += bytes - payload;
    }
    return total && omitted >= total / 64 + (total % 64 != 0);
}

static int fill_sparse_runs(const Block *b, TransferSlot *slot, CUdeviceptr tags, CUfunction check) {
    size_t payload = shadow_bytes(b);
    if (payload >= b->request || (b->request - payload) % TILE_BYTES) return 0;
    size_t expected = (b->request - payload) / FILL_SEGMENT;
    if (expected > TILE_BYTES / sizeof(unsigned)) return 0;
    unsigned *votes = (unsigned *)slot->readback;
    memset(votes, 0, expected * sizeof(unsigned));

    size_t full = b->request / TILE_BYTES;
    unsigned cursor = 0;
    for (size_t i = 0; i < full;) {
        if (!shadow_zero(b, i * TILE_BYTES)) { ++i; continue; }
        size_t first = i;
        do { ++i; } while (i < full && shadow_zero(b, i * TILE_BYTES));
        size_t n = (i - first) * TILE_BYTES;
        if (n / FILL_SEGMENT > expected - cursor) {
            CUDA(real_StreamSynchronize(slot->stream));
            return 0;
        }
        CUdeviceptr data = b->ptr + first * TILE_BYTES;
        CUDA(real_MemsetD8Async(data, 0, n, slot->stream));
        unsigned blocks = (unsigned)(n / FILL_SEGMENT);
        void *args[] = { &data, &tags, &cursor };
        CUDA(real_LaunchKernel(check, blocks, 1, 1, 256, 1, 1, 0, slot->stream, args, NULL));
        cursor += blocks;
    }
    CUDA(real_StreamSynchronize(slot->stream));
    if (cursor != expected) return 0;
    for (unsigned j = 0; j < cursor; ++j)
        if (votes[j] != j + 1) return 0;
    return 1;
}
