/* Independent occupancy and live-byte oracle for the worker's packed pages. */
#include <assert.h>
#include <string.h>
#include "../experiment/compact.h"

static uint32_t state = 0xc001d00du;
static uint32_t pick(void) {
    state = state * 1664525u + 1013904223u;
    return state;
}

static void churn(size_t span) {
    PackedPage page = {0};
    unsigned occupied[512] = {0};
    size_t length[512] = {0}, slots = span / PACK_UNIT;
    for (int iter = 0; iter < 30000; ++iter) {
        size_t i = (pick() >> 12) % slots;
        if (pick() & 0x1000) {
            size_t n = 1 + (pick() >> 8) % (span - PACK_UNIT);
            size_t off = pack_find(&page, span, n);
            size_t expected = span;
            for (size_t j = 0, free_units = 0; j < slots; j++) {
                free_units = occupied[j] ? 0 : free_units+1;
                if (free_units * PACK_UNIT >= n) {
                    expected = (j+1-free_units)*PACK_UNIT;
                    break;
                }
            }
            assert(off == expected);
            if (off < span) {
                pack_insert(&page, off, n);
                length[off/PACK_UNIT] = n;
                for (size_t j = off; j < off+n; j+=PACK_UNIT) {
                    assert(!occupied[j/PACK_UNIT]);
                    occupied[j/PACK_UNIT] = 1;
                }
            }
        } else {
            if (occupied[i] && (iter & 1)) {
                while (!length[i]) --i;
            }
            assert(!pack_remove(&page, i*PACK_UNIT+1));
            assert(pack_remove(&page, i*PACK_UNIT) == !!length[i]);
            assert(!pack_remove(&page, i*PACK_UNIT));
            for (size_t j = 0; j < length[i]; j+=PACK_UNIT) occupied[i+j/PACK_UNIT] = 0;
            length[i] = 0;
        }
        size_t used = 0, end = 0;
        for (size_t j = 0; j < slots; j++) {
            used += occupied[j];
            assert(pack_live(&page, j*PACK_UNIT) == !!length[j]);
            if (length[j]) end = j*PACK_UNIT + length[j];
        }
        assert(page.end == end && page.used == used && end <= span);
    }
}

int main(void) {
    PackedPage p = {0};
    assert(!pack_eligible(0, 1) && !pack_eligible(PACK_MAX+PACK_UNIT, 1));
    assert(!pack_eligible(PACK_MAX, 0) && !pack_eligible(PACK_MAX, PACK_MAX-PACK_UNIT+1));
    assert(!pack_eligible(PACK_MAX-1, 17) && !pack_eligible(4096, 1));
    assert(!pack_remove(&p, SIZE_MAX));
    for (size_t i=0; i<512; i++) {
        size_t n = i%2 ? PACK_UNIT : 1;
        assert(pack_find(&p, PACK_MAX, n) == i*PACK_UNIT);
        pack_insert(&p, i*PACK_UNIT, n);
    }
    assert(pack_find(&p, PACK_MAX, 1) == PACK_MAX);
    for (size_t i=0; i<512; i+=2) assert(pack_remove(&p, i*PACK_UNIT));
    assert(pack_find(&p, PACK_MAX, PACK_UNIT+1) == PACK_MAX);
    for (size_t i=1; i<512; i+=2) assert(pack_remove(&p, i*PACK_UNIT));
    assert(!p.used && !p.end);
    assert(pack_eligible(PACK_MAX, PACK_MAX-PACK_UNIT));
    for (size_t first=PACK_UNIT; first<PACK_MAX; first+=PACK_UNIT) {
        pack_insert(&p, 0, first);
        assert(pack_find(&p, PACK_MAX, PACK_MAX-first)==first);
        size_t tail = pack_score(&p, PACK_MAX, first, PACK_MAX-first);
        pack_insert(&p, first, PACK_MAX-first);
        assert(pack_remove(&p, 0));
        assert(pack_find(&p, PACK_MAX, first)==0);
        assert(pack_score(&p, PACK_MAX, 0, first)==0 && tail>0);
        assert(pack_remove(&p, first));
    }
    churn(65536);
    churn(23*PACK_UNIT);
    churn(PACK_MAX);
    return 0;
}
