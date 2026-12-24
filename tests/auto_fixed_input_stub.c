#include <assert.h>
#include "../experiment/fixed_input.h"

int main(void) {
    uint64_t queries = 0;
    for (uint64_t i = 0; i < 1000000; ++i) {
        queries += fixed_inspect(i);
        assert(queries == fixed_queries(i));
    }
    assert(!fixed_inspect(UINT64_MAX) && fixed_inspect(UINT64_MAX - 63));
    assert(fixed_queries(UINT64_MAX) == fixed_queries(UINT64_MAX - 63));
    const uint64_t base = 0x100000;
    for (uint64_t n = 1; n <= 8193; ++n) {
        uint64_t size = (n + 4095) & ~(uint64_t)4095;
        uint64_t free = 3 * size;
        assert(fixed_interval(n, size, base, base, base, n, free, free));
        assert(fixed_interval(n, size, base, base, base+n-1, 1, free, free));
        assert(!fixed_interval(n, size, base, base, base+n-1, 2, free, free));
        assert(!fixed_interval(n, size, base, base, base-1, 1, free, free));
        assert(!fixed_interval(n, size, base, base, base, 0, free, free));
        assert(!fixed_interval(n, size, base+1, base, base, 1, free, free));
        assert(!fixed_interval(n, size-1, base, base, base, 1, free, free));
        assert(!fixed_interval(n, size+1, base, base, base, 1, free, free));
        assert(!fixed_interval(n, size, base, base, base, 1, free-1, free));
        assert(!fixed_interval(n, size, base, base, base, 1, free, free-1));
    }
    uint64_t max = UINT64_MAX, bound = 32ull << 30;
    assert(!fixed_interval(1, 4096, max, max, max, 1, max, max));
    assert(!fixed_interval(max, 0, base, base, base, 1, max, max));
    assert(!fixed_interval(bound+1, bound+4096, base, base, base, 1, max, max));
    assert(fixed_interval(bound, bound, base, base, base, bound, max, max));
    /* The first lab test registered only the first 12 GiB. Even a
       request near the beginning must reject that plan. */
    assert(!fixed_interval(28852861568ull, 12ull<<30, base, base, base, 1, max, max));
    assert(fixed_interval(28852861568ull, 28852862976ull, base, base, base, 1, max, max));
}
