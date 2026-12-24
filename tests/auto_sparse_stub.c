/* Exercise the exact production directory with short tiles, partial
 * tails, invalid votes and allocator failure during refresh. */
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define TILE_BYTES 128u
typedef struct {
    size_t request, *sparse;
    unsigned char *snapshot;
    int valid;
} Block;
static size_t fail_at, allocs, live;
static void *take(size_t n) {
    if (++allocs == fail_at) return NULL;
    void *p = malloc(n);
    assert(p && n);
    ++live;
    return p;
}
static void retire(void *p) {
    if (p) { assert(live); --live; free(p); }
}
#define malloc take
#define free retire
#include "../experiment/auto_sparse.h"
static unsigned vote[8];
static size_t *measure_layout(const Block *b) {
    return sparse_layout(b->request, vote, 1);
}
#include "../experiment/auto_shadow.h"
#undef malloc
#undef free

int main(void) {
    assert(!sparse_layout(0, vote, 1) && !sparse_layout(512, NULL, 1));
    assert(!sparse_layout(512, vote, 0) && !sparse_layout(512, vote, 33));
    assert(!sparse_layout(SIZE_MAX, vote, 2));
    assert(scan_slices(0) == 1 && scan_slices(8) == 32 && scan_slices(128) == 1);
    for (unsigned n = 8; n < 128; ++n) {
        unsigned k = scan_slices(n);
        assert(k >= 2 && k <= 32 && n * k <= 256);
        unsigned tags[256];
        for (unsigned j = 0; j < n*k; ++j) tags[j] = j + 1;
        for (unsigned j = 0; j < n*k; ++j) {
            /* A missing, stale or misplaced slice must keep its full tile.
               No vote was allocated for the final byte. */
            tags[j] = j % 2 ? 0 : j + 2;
            size_t *map = sparse_layout(n * TILE_BYTES + 1, tags, k);
            assert(map && map[0] == TILE_BYTES + 1 && map[1 + n] == TILE_BYTES);
            for (unsigned t = 0; t < n; ++t)
                assert(map[1+t] == (t == j/k ? 0 : SIZE_MAX));
            retire(map);
            tags[j] = j + 1;
        }
    }
    assert(!live);
    for (size_t tail = 0; tail < TILE_BYTES; ++tail) {
        Block b = {.request = 8 * TILE_BYTES + tail};
        unsigned char source[9 * TILE_BYTES];
        for (unsigned mask = 0; mask < 256; ++mask) {
            memset(source, 0, sizeof source);
            for (unsigned i = 0; i < 8; ++i) {
                vote[i] = mask & (1u << i) ? i+1 : i;
                if (vote[i] != i+1) source[(i+1)*TILE_BYTES-1] = 1;
            }
            /* No vote exists for a short final slice. */
            if (tail) source[b.request-1] = 99;
            assert(prepare_shadows(&b, 1));
            size_t stored = 0;
            for (size_t i = 0; i < b.request; ++i) {
                int empty = !!(mask & (1u << (i/TILE_BYTES)));
                assert(shadow_zero(&b, i) == empty);
                if (!empty) {
                    assert(shadow_at(&b, i) == b.snapshot + stored);
                    b.snapshot[stored++] = source[i];
                }
            }
            assert(stored == shadow_bytes(&b));
            for (size_t i = 0; i < b.request; ++i)
                assert(*shadow_at(&b, i) == source[i]);
            b.valid = 1;
        }
        discard_shadows(&b, 1);
        assert(!live && !b.sparse && !b.snapshot && !b.valid);
    }
    for (size_t failure = 1; failure <= 6; ++failure) {
        Block b[3] = {{.request = 512}, {.request = 512}, {.request = 512}};
        memset(vote, 0, sizeof vote);
        vote[0] = 1;
        allocs = 0;
        fail_at = failure;
        /* Directory OOM uses a plain image. Payload OOM cancels the
           handoff and releases all prior successful reservations. */
        int ok = prepare_shadows(b, 3);
        assert(ok == (int)(failure % 2));
        if (ok) assert(!b[failure/2].sparse && shadow_bytes(&b[failure/2]) == 512);
        else assert(!live);
        fail_at = 0;
        assert(prepare_shadows(b, 3));
        discard_shadows(b, 3);
        assert(!live);
    }
}
