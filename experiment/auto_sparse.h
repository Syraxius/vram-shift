/* Automatic Windows snapshots use the exact OR of every byte in a tile.
 * A directory holds the dense byte count, then one offset per logical tile.
 * SIZE_MAX selects an immutable zero reference for both verify and repair.
 * All streams finish before the gate can retire or replace a directory. */
#pragma once

static size_t *sparse_layout(size_t bytes, const unsigned *scan) {
    if (!bytes || !scan) return NULL;
    size_t tiles = 1 + (bytes - 1) / TILE_BYTES;
    if (tiles >= SIZE_MAX / sizeof(size_t)) return NULL;
    size_t *map = malloc((tiles + 1) * sizeof(*map));
    if (!map) return NULL;
    size_t dense = 0;
    for (size_t i = 0; i < tiles; ++i) {
        size_t left = bytes - i * TILE_BYTES;
        if (left >= TILE_BYTES && scan[i] == i + 1) {
            map[i + 1] = SIZE_MAX;
        } else {
            map[i + 1] = dense;
            dense += left < TILE_BYTES ? left : TILE_BYTES;
        }
    }
    /* Stay on the ordinary path when the directory would cost more. */
    if (bytes - dense <= (tiles + 1) * sizeof(*map)) {
        free(map);
        return NULL;
    }
    map[0] = dense;
    return map;
}

static inline size_t shadow_bytes(const Block *b) {
    return b->sparse ? b->sparse[0] : b->request;
}

static inline int shadow_zero(const Block *b, size_t off) {
    return b->sparse && b->sparse[1 + off / TILE_BYTES] == SIZE_MAX;
}

static inline unsigned char *shadow_at(const Block *b, size_t off) {
    static unsigned char zero[TILE_BYTES];
    if (!b->sparse) return b->snapshot + off;
    size_t pos = b->sparse[1 + off / TILE_BYTES];
    return (pos == SIZE_MAX ? zero : b->snapshot + pos) + off % TILE_BYTES;
}
