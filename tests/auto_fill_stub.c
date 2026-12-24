/* Execute the production fill planner. A readback stays stale until the
 * simulated stream fence. A dropped or misplaced vote must fail closed. */
#include <assert.h>
#include <stdint.h>
#include <string.h>

#define TILE_BYTES 2097152u
#define CUDA(expr) assert((expr) == 0)
typedef uintptr_t CUdeviceptr;
typedef unsigned CUfunction;
typedef struct { CUdeviceptr ptr; size_t request, bytes; unsigned mask; } Block;
typedef struct { unsigned stream; void *readback; } TransferSlot;
static unsigned calls, cursor, fail, pending, touched, *tags;
static Block block;
static CUdeviceptr destination;
static size_t shadow_bytes(const Block *b) { return b->bytes; }
static int shadow_zero(const Block *b, size_t off) {
    assert(off % TILE_BYTES == 0 && off / TILE_BYTES < 8);
    return b->mask & (1u << (off / TILE_BYTES));
}
static int real_MemsetD8Async(CUdeviceptr p, int v, size_t n, unsigned s) {
    assert(!pending && !v && s == 1 && p >= block.ptr && n && n % TILE_BYTES == 0);
    assert(p + n <= block.ptr + block.request);
    for (size_t i = p - block.ptr; i < p + n - block.ptr; i += TILE_BYTES) {
        unsigned bit = 1u << (i / TILE_BYTES);
        assert(shadow_zero(&block, i) && !(touched & bit));
        touched |= bit;
    }
    destination = p;
    pending = (unsigned)n;
    ++calls;
    return 0;
}
static int real_LaunchKernel(CUfunction f, unsigned x, unsigned y, unsigned z,
        unsigned bx, unsigned by, unsigned bz, unsigned shared, unsigned stream,
        void **args, void **extra) {
    assert(f == 2 && x && y == 1 && z == 1 && bx == 256 && by == 1 && bz == 1);
    assert(!shared && stream == 1 && !extra && pending == x * 65536);
    assert(*(CUdeviceptr *)args[0] == destination && *(CUdeviceptr *)args[1] == (CUdeviceptr)tags);
    assert(*(unsigned *)args[2] == cursor && cursor + x <= 256);
    pending = 0;
    cursor += x;
    return 0;
}
static int real_StreamSynchronize(unsigned stream) {
    assert(!pending && stream == 1);
    for (unsigned i = 0; i < cursor; ++i) {
        assert(!tags[i]); /* old results must have been cleared */
        if (i+1 != fail) tags[i] = i+1;
        else if (i % 2) tags[i] = i+2;
    }
    return 0;
}
#include "../experiment/auto_fill.h"

int main(void) {
    Block sizes[2] = {{.request = TILE_BYTES}, {.request = 63 * TILE_BYTES, .bytes = 63 * TILE_BYTES}};
    assert(!worth_prefill(NULL, 0) && !worth_prefill(&(Block){0}, 1));
    assert(worth_prefill(sizes, 2));
    ++sizes[1].request;
    ++sizes[1].bytes;
    assert(!worth_prefill(sizes, 2));
    --sizes[1].bytes;
    assert(worth_prefill(sizes, 2));
    ++sizes[1].bytes;
    ++sizes[1].bytes;
    assert(!worth_prefill(sizes, 2));
    sizes[1].request = SIZE_MAX;
    assert(!worth_prefill(sizes, 2));
    sizes[1].bytes = SIZE_MAX - SIZE_MAX / 64;
    assert(!worth_prefill(sizes + 1, 1));
    --sizes[1].bytes;
    assert(worth_prefill(sizes + 1, 1));
    /* Compare against the direct inequality on a bounded domain.
       Mixed layouts must use aggregate savings, not average fractions. */
    for (unsigned n = 1; n <= 4096; ++n) {
        for (unsigned z = 0; z <= n; ++z) {
            Block parts[2] = {{.request = z}, {.request = n-z, .bytes = n-z}};
            assert(worth_prefill(parts, 2) == (64u * z >= n));
        }
    }
    unsigned scratch[257];
    tags = scratch;
    TransferSlot slot = {1, tags};
    block.ptr = 4096;
    block.request = 8 * TILE_BYTES + 17;
    for (unsigned bits = 1; bits < 256; ++bits) {
        unsigned tiles = 0, runs = 0;
        for (unsigned m = bits; m; m >>= 1) {
            tiles += m & 1;
            runs += (m & 3) == 1;
        }
        block.mask = bits;
        block.bytes = block.request - tiles * TILE_BYTES;
        for (fail = 0; fail <= tiles * 32; ++fail) {
            calls = touched = cursor = 0;
            for (unsigned i = 0; i <= 256; ++i) tags[i] = i+1;
            assert(fill_sparse_runs(&block, &slot, (CUdeviceptr)tags, 2) == !fail);
            assert(touched == bits && calls == runs && cursor == tiles * 32);
            assert(tags[cursor] == cursor+1);
        }
    }
    fail = cursor = 0;
    block.mask = 5;
    block.bytes = block.request - TILE_BYTES;
    touched = 0;
    assert(!fill_sparse_runs(&block, &slot, (CUdeviceptr)tags, 2));
    assert(!pending && touched == 1);
    block.request = (size_t)1 << 36;
    block.bytes = 0;
    assert(!fill_sparse_runs(&block, &slot, (CUdeviceptr)tags, 2));
    assert(!fill_sparse_runs(&(Block){0}, &slot, (CUdeviceptr)tags, 2));
}
