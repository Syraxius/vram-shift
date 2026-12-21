/* Optional nvCOMP 4.2 probe only. Each lane owns its codec buffers.
 * Tile descriptors reside on the device, lengths cross PCIe in both directions.
 * The preallocated raw oracle stays separate from the encoded snapshot. */
#include <nvcomp/ans.h>
#define ANS(call) do { nvcompStatus_t r_ = (call); if (r_ != nvcompSuccess) fault(#call, r_); } while (0)

typedef struct {
    CUdeviceptr raw, encoded;
    size_t size, used, actual;
    nvcompStatus_t status;
} Tile;

static Tile *host_tiles;
static CUdeviceptr device_tiles, scratch[TRANSFER_SLOTS];
static size_t temp_bytes, codec_workspace;
static unsigned char *payload;
static PFN_cuMemcpyDtoHAsync download;
static PFN_cuMemcpyHtoDAsync upload;

static void codec_init(void) {
    size_t out, enc, dec;
    const nvcompBatchedANSOpts_t opts = nvcompBatchedANSDefaultOpts;
    ANS(nvcompBatchedANSCompressGetMaxOutputChunkSize(chunk_bytes, opts, &out));
    ANS(nvcompBatchedANSCompressGetTempSize(1, chunk_bytes, opts, &enc));
    ANS(nvcompBatchedANSDecompressGetTempSize(1, chunk_bytes, &dec));
    temp_bytes = (max(enc, dec) + 255) & ~(size_t)255;
    codec_workspace = (temp_bytes + out) * TRANSFER_SLOTS + count * sizeof(Tile);
    for (size_t lane = 0; lane < TRANSFER_SLOTS; lane++)
        CUDA(real_MemAlloc(&scratch[lane], temp_bytes + out));
    CUDA(real_MemAllocHost((void **)&payload, bytes));
    CUDA(real_MemAllocHost((void **)&host_tiles, count * sizeof(Tile)));
    CUDA(real_MemAlloc(&device_tiles, count * sizeof(Tile)));
    for (size_t i = 0; i < count; i++)
        host_tiles[i] = (Tile){.raw = blocks[i].ptr, .size = chunk_bytes,
            .encoded = scratch[i % TRANSFER_SLOTS] + temp_bytes};
    CUDA(real_MemcpyHtoD(device_tiles, host_tiles, count * sizeof(Tile)));
}

static void codec_destroy(void) {
    for (size_t lane = 0; lane < TRANSFER_SLOTS; lane++) CUDA(real_MemFree(scratch[lane]));
    CUDA(real_MemFree(device_tiles));
    CUDA(real_MemFreeHost(payload));
    CUDA(real_MemFreeHost(host_tiles));
}

static size_t codec_index(CUdeviceptr addr, size_t n, CUstream stream) {
    size_t i = (addr - blocks[0].ptr) / chunk_bytes;
    if (n != chunk_bytes || i >= count || addr != blocks[i].ptr ||
        stream != pool.slots[i % TRANSFER_SLOTS].stream) fault("codec-lane", -1);
    return i;
}

/* The bench substitutes only the payload copies. The ordinary upload,
 * independent full readback and exact comparison stay on the same lane. */
static CUresult CUDAAPI encode_tile(void *dst, CUdeviceptr src, size_t n, CUstream stream) {
    (void)dst;
    size_t i = codec_index(src, n, stream);
    Tile *d = (Tile *)device_tiles + i, *h = host_tiles + i;
    ANS(nvcompBatchedANSCompressAsync((const void *const *)&d->raw, &d->size, n, 1,
        (void *)scratch[i % TRANSFER_SLOTS], temp_bytes, (void *const *)&d->encoded, &d->used,
        nvcompBatchedANSDefaultOpts, stream));
    CUDA(download(&h->used, (CUdeviceptr)&d->used, sizeof(size_t), stream));
    CUDA(real_StreamSynchronize(stream));
    if (!h->used) fault("empty-encoding", -1);
    if (h->used >= n) {
        h->used = n;
        return download(payload + i * n, src, n, stream);
    }
    return download(payload + i * n, h->encoded, h->used, stream);
}

static CUresult CUDAAPI decode_tile(CUdeviceptr dst, const void *src, size_t n, CUstream stream) {
    (void)src;
    size_t i = codec_index(dst, n, stream);
    Tile *d = (Tile *)device_tiles + i, *h = host_tiles + i;
    if (h->used == n) return upload(dst, payload + i * n, n, stream);
    CUDA(upload(h->encoded, payload + i * n, h->used, stream));
    ANS(nvcompBatchedANSDecompressAsync((const void *const *)&d->encoded, &d->used, &d->size,
        &d->actual, 1, (void *)scratch[i % TRANSFER_SLOTS], temp_bytes,
        (void *const *)&d->raw, &d->status, stream));
    return CUDA_SUCCESS;
}

static void codec_check(void) {
    CUDA(real_MemcpyDtoH(host_tiles, device_tiles, count * sizeof(Tile)));
    for (size_t i = 0; i < count; i++) {
        Tile h = host_tiles[i];
        if (h.used < chunk_bytes && (h.status != nvcompSuccess || h.actual != chunk_bytes))
            fault("decode", h.status);
    }
}
