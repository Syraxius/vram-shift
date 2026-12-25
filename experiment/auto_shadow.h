/* The active shadow cache only contains ordinary private malloc buffers.
 * Temporary pinned slices are attached after preparation and detached
 * after verified restore, before the application or the cache can run.
 * A live mapping stays authoritative until the entire save has completed.
 * Never call these helpers while a block is parked or being restored. */
#pragma once

static void discard_shadows(Block *items, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        free(items[i].sparse);
        items[i].sparse = NULL;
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
        size_t old = shadow_bytes(b);
        size_t *layout = measure_layout(b);
        if (layout || b->sparse) b->valid = 0;
        free(b->sparse);
        b->sparse = layout;
        size_t need = shadow_bytes(b);
        if (b->snapshot && need == old) continue;
        free(b->snapshot);
        b->snapshot = NULL;
        b->valid = 0;
        if (!need) continue;
        b->snapshot = malloc(need);
        if (!b->snapshot) {
            discard_shadows(items, n);
            return 0;
        }
    }
    return 1;
}
