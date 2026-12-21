/* Independent scalar reference for the production PTX, including partial
 * words. The host accumulates moments in address order, without a tree. */
#include <stdint.h>
static Tag reference_stripe(const unsigned char *src, size_t n) {
    assert(n > 0 && n <= SCAN_UNIT);
    unsigned a[256], b[256];
    uint64_t sum = 0, weighted = 0;
    Tag tag = {0, 0, 0, 0, 0, 0, 0};
    for (unsigned t = 0; t < 256; ++t) {
        a[t] = t + 1;
        b[t] = 2166136261u;
    }
    for (unsigned i = 0; i < n; i += 4) {
        unsigned w = 0, t = (i / 4) % 256;
        for (unsigned k = 0; k < 4 && i+k < n; ++k)
            w |= (unsigned)src[i+k] << (8*k);
        tag.any |= w;
        sum += w;
        weighted += (uint64_t)i * w;
        a[t] = (a[t] ^ w) * 16777619u;
        a[t] ^= a[t] >> 15;
        b[t] = ((b[t] + w) ^ i) * 2246822519u;
        b[t] ^= b[t] >> 13;
    }
    for (unsigned t = 0; t < 256; ++t) {
        tag.a += a[t];
        tag.b += b[t];
    }
    tag.sum_lo = (unsigned)sum;
    tag.sum_hi = (unsigned)(sum >> 32);
    tag.weighted_lo = (unsigned)weighted;
    tag.weighted_hi = (unsigned)(weighted >> 32);
    return tag;
}
