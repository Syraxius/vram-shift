/* Capacity is expressed in complete MiB. Round reservations up, the
 * device down. A historical peak is a hint, never a grant. */
#pragma once
#include "automatic.h"

static inline uint64_t window_mib(uint64_t bytes) {
    return (bytes >> 20) + !!(bytes & 1048575u);
}

static inline uint64_t window_limit(uint64_t total) {
    uint64_t mib = total >> 20;
    if (mib > auto_window_max || mib <= auto_window_floor) return 0;
    uint64_t reserve = (mib + auto_window_div - 1) / auto_window_div;
    if (reserve < auto_window_floor) reserve = auto_window_floor;
    return mib - reserve;
}

/* Smaller clients have their own shared-seat protocol. An unknown or
 * over-budget peer always gets the original full save. */
static inline int window_large(uint64_t limit, uint64_t peak) {
    return limit <= auto_window_max && peak > limit / 2 && peak < limit;
}

/* An allocator may release its scratch arena between requests.
 * Hold growth credit for a burst, even if the first peak was smaller. */
static inline uint64_t window_request(uint64_t limit, uint64_t peak) {
    if (!limit || limit > auto_window_max || peak <= limit / 3 || peak >= limit) return 0;
    uint64_t burst = (5 * limit + 7) / 8;
    return peak > burst ? peak : burst;
}

static inline uint64_t window_room(uint64_t limit, uint64_t mine, uint64_t other) {
    return window_large(limit, mine) && window_large(limit, other) ? limit - other : 0;
}

/* Save an extra eighth of the unused room for transient driver and
 * desktop allocations. This reduces both the lock and the span budget. */
static inline uint64_t window_keep_limit(uint64_t room) {
    if (room > auto_window_max) return 0;
    return room - (room + 7) / 8;
}

static inline uint64_t window_credit(uint64_t free_ram, uint64_t free_commit) {
    uint64_t spare = free_ram < free_commit ? free_ram : free_commit;
    uint64_t part = spare / auto_window_host_div;
    return part < auto_window_pin ? part : auto_window_pin;
}

static inline int window_fits(uint64_t allowance, uint64_t used, uint64_t added) {
    return added && used <= allowance && added <= allowance - used;
}

/* Two transfers per handoff. Spend at most half a quantum extra once,
 * only while a high-priority returning writer actually stays busy. */
static inline uint64_t window_turn(int fast, unsigned base, uint64_t restore) {
    if (!fast || base != auto_quantum[2]) return base;
    uint64_t cap = base / 2;
    return base + (restore >= (cap + 1) / 2 ? cap : 2 * restore);
}

static inline int window_quiet(int guard, uint64_t age, uint64_t quiet, int rested) {
    if (guard && age < auto_window_start) return 0;
    return quiet >= auto_idle_ms[!guard && rested ? 2 : 0];
}
