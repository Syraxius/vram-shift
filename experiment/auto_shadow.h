/* In automatic Windows sessions snapshots are ordinary, private malloc buffers.
 * No file maps, pinned ranges, packing, remote aliases or generation reuse.
 * A live mapping stays authoritative until the entire save has completed.
 * Never call these helpers while a block is parked or being restored. */
#pragma once

static void discard_shadows(Block *items, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        free(items[i].snapshot);
        items[i].snapshot = NULL;
        items[i].valid = 0;
    }
}

/* The gate is closed and the device has drained. Allocate only for the
 * reclaimable prefix. An OOM must leave every device mapping untouched.
 * Empty the cache too so a later, smaller request can make progress. */
static int prepare_shadows(Block *items, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        Block *b = &items[i];
        if (b->snapshot) continue;
        b->valid = 0;
        b->snapshot = malloc(b->request);
        if (!b->snapshot) {
            discard_shadows(items, n);
            return 0;
        }
    }
    return 1;
}
