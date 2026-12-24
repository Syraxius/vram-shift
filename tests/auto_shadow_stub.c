#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include "../experiment/automatic.h"

typedef struct {
    unsigned char *snapshot;
    size_t request;
    int valid;
    size_t *sparse;
} Block;

static size_t allocations, fail_at, live;
static unsigned char *take(size_t bytes) {
    if (++allocations == fail_at) return NULL;
    unsigned char *p = malloc(bytes);
    assert(p);
    ++live;
    return p;
}
static void retire(void *p) {
    if (p) {
        assert(live);
        --live;
        free(p);
    }
}
static size_t *measure_layout(const Block *b) { (void)b; return NULL; }
static size_t shadow_bytes(const Block *b) { return b->request; }
#define malloc take
#define free retire
#include "../experiment/auto_shadow.h"
#undef free
#undef malloc

int main(void) {
    enum { N = 6 };
    assert(prepare_shadows(NULL, 0));
    for (unsigned mask = 0; mask < (1u << N); ++mask) {
        for (unsigned miss = 0; miss <= N; ++miss) {
            Block b[N + 1] = {0};
            unsigned missing = 0;
            allocations = fail_at = 0;
            for (unsigned i = 0; i < N; ++i) {
                b[i].request = 17 + 3 * i;
                if (mask & (1u << i)) {
                    b[i].snapshot = take(b[i].request);
                    memset(b[i].snapshot, 7, b[i].request);
                    b[i].valid = 1;
                } else ++missing;
            }
            unsigned char held = 42;
            b[N] = (Block){&held, 1, 1, NULL};
            allocations = 0;
            fail_at = miss;
            int ok = prepare_shadows(b, N);
            assert(ok == (!miss || miss > missing));
            assert(live == (ok ? N : 0));
            if (!ok) {
                for (unsigned i = 0; i < N; ++i) assert(!b[i].snapshot && !b[i].valid);
                fail_at = 0;
                assert(prepare_shadows(b, N));
            }
            for (unsigned i = 0; i < N; ++i) {
                if (ok && (mask & (1u << i))) assert(b[i].snapshot[0] == 7);
                memset(b[i].snapshot, 1, b[i].request);
            }
            size_t saved = allocations;
            assert(prepare_shadows(b, N) && allocations == saved);
            discard_shadows(b, N);
            discard_shadows(b, N);
            assert(!live && b[N].snapshot == &held && b[N].valid && held == 42);
        }
    }
    for (unsigned i = 0; i < 8; ++i) assert(auto_trim[i] == (i == 7));
    return 0;
}
