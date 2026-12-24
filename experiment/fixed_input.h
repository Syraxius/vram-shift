/* Eligibility for a single immutable, owner-declared file view. The owner
 * keeps the view alive until release and excludes any competing registration. */
#pragma once
#include <stdint.h>

/* One-based upload index under capture_guard. Sampling can only defer
 * detection. All positive results must still pass the entire view check. */
static int fixed_inspect(uint64_t index) {
    return index && (index <= 64 || (index - 64) % 128 == 0);
}

static uint64_t fixed_queries(uint64_t count) {
    return count <= 64 ? count : 64 + (count - 64) / 128;
}

static int fixed_interval(uint64_t bytes, uint64_t extent, uint64_t start,
                          uint64_t base, uint64_t address, uint64_t length,
                          uint64_t physical, uint64_t commit) {
    const uint64_t maximum = 32ull << 30;
    if (!bytes || bytes > maximum || !base || start != base ||
        extent != ((bytes + 4095) / 4096) * 4096 || extent > UINT64_MAX - base)
        return 0;
    if (!length || address < base || length > bytes || address - base > bytes - length)
        return 0;
    /* No budget truncation. A range spanning a registration edge can
       change a valid CUDA copy into CUDA_ERROR_INVALID_VALUE. */
    return extent <= physical / 3 && extent <= commit / 3;
}
