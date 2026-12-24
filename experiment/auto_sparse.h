/* Automatic Windows snapshots use the exact OR of every byte in a tile.
 * A directory holds the dense byte count, then one offset per logical tile.
 * SIZE_MAX selects an immutable zero reference for both verify and repair.
 * All streams finish before the gate can retire or replace a directory. */
#pragma once

/* Spread small scans over more SMs. At most 256 votes for a split grid.
 * Large mappings already expose enough independent tiles. */
static inline unsigned scan_slices(size_t tiles) {
    return tiles >= 8 && tiles < 128 ? (unsigned)(256 / tiles) : 1;
}

static inline int unanimous(const unsigned *scan, size_t i, unsigned slices) {
    size_t first = i * slices;
    for (unsigned j = 0; j < slices; ++j)
        if (scan[first + j] != first + j + 1) return 0;
    return 1;
}

static size_t *sparse_layout(size_t bytes, const unsigned *scan, unsigned slices) {
    if (!bytes || !scan || !slices || slices > 32 || bytes / TILE_BYTES > UINT32_MAX / slices)
        return NULL;
    size_t tiles = 1 + (bytes - 1) / TILE_BYTES;
    if (tiles >= SIZE_MAX / sizeof(size_t)) return NULL;
    size_t *map = malloc((tiles + 1) * sizeof(*map));
    if (!map) return NULL;
    size_t dense = 0;
    for (size_t i = 0; i < tiles; ++i) {
        size_t left = bytes - i * TILE_BYTES;
        if (left >= TILE_BYTES && unanimous(scan, i, slices)) {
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
