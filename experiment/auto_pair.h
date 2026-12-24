/* Admission for automatic, fixed-working-set clients. Admission is local
 * to a user and remains incompatible with an exclusive catalog or cold
 * start. Each shared reader must hold a distinct OS slot until it parks. */
#pragma once
#include "automatic.h"

typedef struct {
    uint64_t total, peak;
    int proven;
} WarmSample;

/* Two consecutive exclusive samples. Include external device use in
 * both estimates. Reject churn, missing telemetry and mixed capacities. */
static void observe_warm(WarmSample *s, uint64_t total, uint64_t available, uint64_t tracked) {
    if (!total || available > total || tracked > total) {
        *s = (WarmSample){0};
        return;
    }
    uint64_t used = total - available;
    if (tracked > used) used = tracked;
    uint64_t prior = s->peak;
    uint64_t high = prior > used ? prior : used;
    uint64_t delta = high - (prior < used ? prior : used);
    int consistent = prior && s->total == total && delta <= auto_drift;
    int fits = total >= auto_margin && high <= (total - auto_margin) / 2;
    s->proven = auto_pair_ok[consistent + 2 * fits + 4 * (used != 0)];
    s->total = total;
    s->peak = s->proven ? high : used;
}

static inline int warm_fits(const WarmSample *s, uint64_t total, uint64_t available) {
    return s->proven && total == s->total && available <= total &&
        available >= auto_margin / 2 && s->peak <= available - auto_margin / 2;
}
