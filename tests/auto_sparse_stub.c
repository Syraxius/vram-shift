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
    return sparse_layout(b->request, vote);
}
#include "../experiment/auto_shadow.h"
#undef malloc
#undef free

int main(void) {
    assert(!sparse_layout(0, vote) && !sparse_layout(512, NULL));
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
