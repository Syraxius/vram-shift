/* Admission for automatic, fixed-working-set clients. Admission is local
 * to a user and remains incompatible with an exclusive catalog or cold
 * start. Each shared reader must hold a distinct OS slot until it parks. */
#pragma once
#include "automatic.h"

typedef struct {
    uint64_t total, peak;
    int proven;
} WarmSample;

/* This credit is part of a slot's half of usable memory. It never
 * borrows from the other slot, or from the device-wide reserve. */
static inline uint64_t scratch_limit(const WarmSample *s) {
    if (!s->proven || !s->peak || s->total < auto_margin) return 0;
    uint64_t half = (s->total - auto_margin) / 2;
    if (s->peak >= half) return 0;
    uint64_t spare = half - s->peak;
    return spare < auto_scratch_cap ? spare : auto_scratch_cap;
}

static inline int debit_scratch(uint64_t *left, uint64_t n, uint64_t quantum) {
    /* Bound both operands before rounding. No refunds on failure or free. */
    if (!n || !quantum || n > *left || quantum > *left || *left > auto_scratch_cap) return 0;
    uint64_t rounded = ((n + quantum - 1) / quantum) * quantum;
    if (rounded > *left) return 0;
    *left -= rounded;
    return 1;
}

/* An active join starts only on a real return, while the first writer
 * holds both slots. Permit ordinary work between two closed-gate samples.
 * Every potentially growing call sets changed before entering the driver,
 * even on failure. Allow one fresh start and never reuse a failed pair. */
typedef struct {
    WarmSample sample;
    uint64_t at;
    int changed, restarted;
} ActiveProbe;

static inline int active_spaced(const ActiveProbe *p, uint64_t now) {
    return now >= p->at && now - p->at >= auto_quiet_ms;
}

static inline WarmSample active_prior(const ActiveProbe *p) {
    return p->changed ? (WarmSample){0} : p->sample;
}

enum { REFUSE_ACTIVE, RETRY_ACTIVE, VALIDATE_ACTIVE };
static inline unsigned active_step(ActiveProbe *p, WarmSample current, int live, uint64_t now) {
    int valid = live && current.peak && current.total >= auto_margin &&
        current.peak <= (current.total - auto_margin) / 2;
    int have = p->sample.peak != 0;
    unsigned result = auto_active_step[valid + 2 * have + 4 * p->changed + 8 * p->restarted];
    if (result == RETRY_ACTIVE) {
        *p = (ActiveProbe){ .sample = current, .at = now, .restarted = have };
        return result;
    }
    int accept = auto_active_accept[(result == VALIDATE_ACTIVE) + 2 * active_spaced(p, now) +
                                    4 * !!current.proven + 8 * !!live];
    *p = (ActiveProbe){0};
    return accept ? VALIDATE_ACTIVE : REFUSE_ACTIVE;
}

/* A preflight is local to the first exclusive grant. Reopen the gate
 * between readings. Only the next drain may consume this observation. */
typedef struct {
    WarmSample sample;
    uint64_t activity, at;
    int tried;
} IdleProbe;

static inline int begin_idle_probe(IdleProbe *p, WarmSample sample, int initial,
                                   int quiet, uint64_t activity, uint64_t now) {
    int bounded = sample.peak && sample.total >= auto_margin &&
        sample.peak <= (sample.total - auto_margin) / 2;
    int take = auto_initial_probe[!!initial + 2 * !p->tried + 4 * !!quiet + 8 * bounded];
    p->tried = 1;
    if (take) {
        p->sample = sample;
        p->activity = activity;
        p->at = now;
    }
    return take;
}

static inline WarmSample idle_prior(IdleProbe *p, WarmSample old, int initial,
                                    uint64_t activity, uint64_t now) {
    int unchanged = p->activity == activity;
    int spaced = now >= p->at && now - p->at >= auto_quiet_ms;
    int use = auto_idle_prior[!!initial + 2 * (p->sample.peak != 0) + 4 * unchanged + 8 * spaced];
    WarmSample prior = use ? p->sample : old;
    p->sample = (WarmSample){0};
    return prior;
}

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
