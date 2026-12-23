/* Included only in the managed Windows worker. The block owns its metadata
 * across table permutations and fresh physical mappings. */
#include "eligible.h"
#include "tile_scan.h"
_Static_assert(sizeof(Tag) == 28, "PTX result stride");
#define TILE_BYTES (2u << 20)
#define MAX_TAGS ((20ull << 30) / SCAN_UNIT)
typedef struct {
    U64 compared, unchanged, zeros, filled, delta, checked, early;
} TileStats;
static TileStats stats;
static int inspect_tiles, skip_zero, delta_tiles, gpu_check, split_allocations, overlap;
static int batch_tiles, compact_pages;
static CUfunction scan_fn;
static CUdeviceptr scan_result;
static Tag *scratch_tags;
static int scan_disabled;
static size_t spilled, preloaded;
static size_t saving_first, saving_end, restoring_first, restoring_end;

static void tile_options(void) {
    const char *s = getenv("NVSB_TILES");
    if (!s || !adaptive) return;
    unsigned f = (unsigned)strtoul(s, NULL, 10);
    compact_pages = !!(f & 512);
    inspect_tiles = f & 1;
    skip_zero = f & 2;
    delta_tiles = f & 4;
    gpu_check = f & 8;
    split_allocations = f & 16;
    overlap = f & 32;
    double_buffer = !!(f & 64);
    batch_tiles = (f & 256) && double_buffer && (f & 14);
    if ((f & 15) || double_buffer) chunk_bytes = TILE_BYTES;
}

static void forget_tiles(Block *b) {
    free(b->tags);
    free(b->actions);
    b->tags = NULL;
    b->actions = NULL;
}

static size_t tag_count(size_t bytes) {
    return (bytes + SCAN_UNIT - 1) / SCAN_UNIT;
}

static int start_scanner(void) {
    if (scan_disabled) return 0;
    if (scan_fn) return 1;
    scan_disabled = 1;
    CUmodule mod;
    CUfunction fn;
    if (((PFN_cuModuleLoadData)entry("cuModuleLoadData", 2000))(&mod, tile_ptx) != CUDA_SUCCESS ||
        ((PFN_cuModuleGetFunction)entry("cuModuleGetFunction", 2000))(&fn, mod, "scan") != CUDA_SUCCESS)
        return 0;
    scratch_tags = malloc(MAX_TAGS * sizeof(Tag));
    if (!scratch_tags) return 0;
    if (real_MemAlloc(&scan_result, MAX_TAGS * sizeof(Tag)) != CUDA_SUCCESS) {
        free(scratch_tags);
        scratch_tags = NULL;
        return 0;
    }
    scan_fn = fn;
    scan_disabled = 0;
    return 1;
}

static void enqueue_scan(const Block *b, size_t base) {
    size_t tags = tag_count(b->request);
    if (!tags || tags > MAX_TAGS - base) fault("scan-range", -1);
    CUdeviceptr dst = scan_result + base * sizeof(Tag);
    void *args[] = { (void *)&b->ptr, (void *)&b->request, &dst };
    CUstream stream = pool.slots[0].stream;
    CUDA(real_LaunchKernel(scan_fn, (unsigned)tags, 1, 1, 256, 1, 1, 0, stream, args, NULL));
}
static void collect_scans(size_t tags) {
    CUDA(real_StreamSynchronize(pool.slots[0].stream));
    CUDA(real_MemcpyDtoH(scratch_tags, scan_result, tags * sizeof(Tag)));
}

/* Allocate consecutive, disjoint stripes on one stream. The caller consumes
 * the entire batch before reusing scratch_tags. Blocks with no scan occupy
 * no stripes, including protected blocks that kept an earlier descriptor. */
static size_t save_tags(const Block *b) {
    return !b->skip && b->request >= SCAN_UNIT ? tag_count(b->request) : 0;
}

static size_t scan_batch(size_t first, size_t end, size_t limit, size_t *used) {
    *used = 0;
    if (!(skip_zero || delta_tiles || gpu_check) || !fast_save) return end;
    size_t stop = first;
    for (; stop < end; stop++) {
        const Block *b = blocks + stop;
        size_t tags = save_tags(b);
        if (!tags) continue;
        if (tags > limit - *used) {
            if (!*used) return stop + 1; /* Oversize input uses a plain copy. */
            break;
        }
        if (!*used && (!pool_init() || !start_scanner())) return end;
        enqueue_scan(b, *used);
        *used += tags;
        if (!batch_tiles) {
            stop++;
            break;
        }
    }
    if (*used) collect_scans(*used);
    return stop;
}

/* Return bytes requiring a DtoH save. A cold, remapped, trimmed or
 * untagged snapshot must always establish a new baseline. */
static size_t plan_save(Block *b, const Tag *scan) {
    if (b->skip) {
        /* A continuously protected block can reuse its zero descriptors
           even when the entire save is skipped. Account for those fills. */
        if (b->actions) {
            for (size_t off = 0; off < b->request; off += TILE_BYTES) {
                if (b->actions[off / TILE_BYTES] != 1) continue;
                size_t n = b->request - off;
                if (n > TILE_BYTES) n = TILE_BYTES;
                stats.zeros += n;
                stats.filled += n;
            }
        }
        return 0;
    }
    if (!scan) {
        forget_tiles(b);
        return b->request;
    }
    size_t total = tag_count(b->request) * sizeof(Tag);
    int known = b->valid && b->tags != NULL;
    if (!b->tags) b->tags = malloc(total);
    if (!b->actions) b->actions = malloc((b->request + TILE_BYTES - 1) / TILE_BYTES);
    if (!b->tags || !b->actions) {
        forget_tiles(b);
        return b->request;
    }
    size_t moved = 0;
    for (size_t off = 0; off < b->request; off += TILE_BYTES) {
        size_t len = b->request - off;
        if (len > TILE_BYTES) len = TILE_BYTES;
        size_t first = off / SCAN_UNIT, tags = tag_count(len);
        unsigned any = 0;
        for (size_t k = first; k < first + tags; k++) any |= scan[k].any;
        int same = known && !memcmp(scan + first, (Tag *)b->tags + first, tags * sizeof(Tag));
        unsigned idx = (!any && skip_zero) + 2u * known + 4u * !!delta_tiles + 8u * same;
        unsigned action = b->actions[off / TILE_BYTES] = tile_action[idx];
        if (!any) stats.zeros += len;
        if (known) stats.compared += len;
        if (same) stats.unchanged += len;
        if (action == 1) {
            /* Keep an exact host image for byte checks, fallback and trim. */
            if (!same) memset(b->snapshot + off, 0, len);
            stats.filled += len;
        } else if (action == 2) stats.delta += len;
        else moved += len;
    }
    memcpy(b->tags, scan, total);
    return moved;
}

static int zero_fill(const Block *b, size_t off) {
    return b->actions && b->actions[off / TILE_BYTES] == 1;
}

/* Collapse consecutive tiles into a single DMA only when neither direction
 * needs the slot's staging buffers. All lanes must compute the same runs.
 * Save callers already skip zeros and unchanged tiles. On restore an
 * unchanged tile still needs uploading, so only the fill boundary matters. */
static size_t direct_run(const Block *b, size_t off, size_t chunk, int restore) {
    size_t left = b->request - off;
    if (left <= chunk) return left;
    if (!batch_tiles || chunk != TILE_BYTES || !b->pinned || b->disk || inspect_tiles ||
        (restore && !(gpu_check && b->tags))) return chunk;
    size_t n = chunk;
    while (n < left && n < 8 * TILE_BYTES) {
        if (restore ? zero_fill(b, off + n) != zero_fill(b, off) :
                      (b->actions && b->actions[(off+n) / TILE_BYTES])) break;
        n += left - n < TILE_BYTES ? left - n : TILE_BYTES;
    }
    return n;
}

static void check_tags(size_t first, size_t end) {
    if (!gpu_check) return;
    /* Disjoint outputs on one ordered stream. Flush before scratch reuse. */
    while (first < end) {
        size_t stop = first, tags = 0;
        for (; stop < end; stop++) {
            const Block *b = &blocks[stop];
            if (!b->tags) continue;
            size_t n = tag_count(b->request);
            if (tags && (!double_buffer || n > MAX_TAGS - tags)) break;
            enqueue_scan(b, tags);
            tags += n;
        }
        if (tags) collect_scans(tags);
        size_t cursor = 0;
        for (; first < stop; first++) {
            const Block *b = &blocks[first];
            if (!b->tags) continue;
            size_t n = tag_count(b->request);
            if (memcmp(b->tags, scratch_tags + cursor, n * sizeof(Tag))) {
#ifdef NVSB_APP
                repair_block(b);
                enqueue_scan(b, cursor);
                collect_scans(cursor + n);
                if (memcmp(b->tags, scratch_tags + cursor, n * sizeof(Tag)))
#endif
                    fault("restore-fingerprint", -1);
            }
            stats.checked += b->request;
            cursor += n;
        }
    }
}
