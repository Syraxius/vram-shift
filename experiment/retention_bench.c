/* CPU only. Use the exact same worker function as the CUDA path. */
#define MAX_BLOCKS 4096
#define main vmm_regressions
#include "../tests/vmm_stub.c"
#undef main
#include <stdio.h>
#include <time.h>

static Block ref[MAX_BLOCKS];
static double us(void) { return (double)clock() * 1000000.0 / CLOCKS_PER_SEC; }
int main(void) {
    double_buffer = 1;
    for (size_t n = 64; n <= MAX_BLOCKS; n *= 8) {
        for (unsigned round = 0; round <= 10; ++round) {
            for (size_t i = 0; i < n; ++i) {
                size_t size = (1 + sample()%5) * TILE_BYTES;
                ref[i] = blocks[i] = (Block){.ptr=2048*(i+1), .span=size, .request=size,
                    .candidate=sample()%6==0, .remote=sample()%9==0, .heat=sample()%4, .pinned=sample()&1};
            }
            size_t budget = n * 3 * TILE_BYTES / 2, left = 0;
            double timing[2];
            for (int pass = 0; pass < 2; ++pass) {
                int tree = pass ^ (round & 1);
                count = n;
                double start = us();
                if (tree) {
                    retain_backing(budget);
                } else {
                    for (size_t i=0; i<n; ++i) ref[i].cost = retention_cost(&ref[i]);
                    left = reference(ref, n, budget);
                }
                timing[tree] = us()-start;
            }
            CHECK(left == n-retained);
            for (size_t i = 0; i < n; ++i) CHECK(ref[i].ptr == blocks[i].ptr);
            count = n-retained;
            join_backing();
            if (round) printf("%zu %u %.0f %.0f\n",n,round,timing[0],timing[1]);
        }
    }
    return 0;
}
