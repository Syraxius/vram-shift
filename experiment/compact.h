/* One private VMM mapping, many disjoint synchronous allocations. Metadata
 * follows the mapping through table permutations. The heap lock serializes
 * all changes. Slot lengths are exact bytes and only starts are populated. */
#pragma once
#include <stdint.h>
#include <stddef.h>
#define PACK_UNIT 4096u
#define PACK_MAX (2u << 20)
typedef struct {
    uint32_t length[PACK_MAX / PACK_UNIT];
    size_t used, end; /* occupied units, last live byte + 1 */
} PackedPage;

static size_t pack_units(size_t n) {
    return (n + PACK_UNIT - 1) / PACK_UNIT;
}

static int pack_eligible(size_t span, size_t n) {
    return span >= 16 * PACK_UNIT && span <= PACK_MAX && !(span % PACK_UNIT)
        && n && n <= span - PACK_UNIT;
}

/* Return span on a miss. Skip whole live allocations. A dense prefix
 * lets the common append case avoid walking any metadata. */
static size_t pack_find(const PackedPage *p, size_t span, size_t n) {
    if (!pack_eligible(span, n)) return span;
    size_t need = pack_units(n), limit = span / PACK_UNIT;
    if (need > limit - p->used) return span;
    size_t tail = pack_units(p->end);
    if (tail == p->used) return tail * PACK_UNIT;
    size_t run = 0;
    for (size_t i = 0; i < limit;) {
        if (p->length[i]) {
            i += pack_units(p->length[i]);
            run = 0;
        } else {
            ++i;
            if (++run == need) return (i - need) * PACK_UNIT;
        }
    }
    return span;
}

/* Prefer a gap within the transferred prefix, then the smallest remaining
 * capacity. A score of zero is optimal. The bound is below 2^31 even at
 * the largest permitted mapping, and a choice never relocates live data. */
static inline size_t pack_score(const PackedPage *p, size_t span, size_t off, size_t n) {
    size_t growth = off + n > p->end ? off + n - p->end : 0;
    size_t remaining = span / PACK_UNIT - p->used - pack_units(n);
    return growth * (1 + PACK_MAX / PACK_UNIT) + remaining;
}

/* Called only with a successful pack_find under the same lock. */
static void pack_insert(PackedPage *p, size_t offset, size_t n) {
    p->length[offset / PACK_UNIT] = (uint32_t)n;
    p->used += pack_units(n);
    if (offset + n > p->end) p->end = offset + n;
}

static int pack_live(const PackedPage *p, size_t offset) {
    return offset < p->end && !(offset % PACK_UNIT) && p->length[offset / PACK_UNIT];
}

/* Reject interior, stale and misaligned frees. A released prefix never
 * changes the address of a surviving allocation. */
static int pack_remove(PackedPage *p, size_t offset) {
    if (!pack_live(p, offset)) return 0;
    size_t i = offset / PACK_UNIT, n = p->length[i];
    p->length[i] = 0;
    p->used -= pack_units(n);
    if (offset + n == p->end) {
        while (i && !p->length[i]) --i;
        p->end = i * PACK_UNIT + p->length[i];
    }
    return 1;
}
