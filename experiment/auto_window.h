/* Windows automatic mode, single visible device. A cached mapping is
 * private, inaccessible to app calls while parked, and always revocable.
 * Byte-range locks are crash-released. No process reads addresses, data,
 * handles or commands from another process. The normal lease is unchanged.
 *
 * "return-size": an exclusive prefix advertises a waiting writer's peak.
 * "return-space": a parked client reserves a prefix or suffix. A writer
 * must find its own extent free before using the fast path. Physical
 * mapping and the ordinary retry protocol decide whether it can run.
 * "return-recall": an exclusive lock asks all parked holders to drain their
 * own suffix. Each has reserved snapshot storage before giving up the GPU.
 */
#pragma once
#include "auto_window_policy.h"

static AutoFile window_space = INVALID_HANDLE_VALUE;
static AutoFile window_hint = INVALID_HANDLE_VALUE;
static AutoFile window_signal = INVALID_HANDLE_VALUE;
static size_t window_peak, window_allowance;
static int window_fast;
static U64 window_since;

static void window_close(AutoFile *f) {
    if (FILE_OK(*f)) AUTO_CLOSE(*f);
    *f = INVALID_HANDLE_VALUE;
}

/* Return 1 for success, 0 for a conflict, -1 for any other failure.
 * This protocol uses one byte per MiB, including at the largest limit. */
static int window_lock(AutoFile file, U64 first, U64 n, int hold) {
    if (!FILE_OK(file) || !n || first >= auto_window_max || n > auto_window_max - first)
        return -1;
    OVERLAPPED o = { .Offset = (DWORD)first };
    if (!LockFileEx(file, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY,
                    0, (DWORD)n, 0, &o))
        return GetLastError() == ERROR_LOCK_VIOLATION ? 0 : -1;
    return hold || UnlockFileEx(file, 0, (DWORD)n, 0, &o) ? 1 : -1;
}

static int window_edge(AutoFile file, U64 limit, U64 n, int hold) {
    if (!n || n > limit || limit > auto_window_max) return 0;
    int rc = window_lock(file, 0, n, hold);
    if (rc == 0 && n < limit) rc = window_lock(file, limit-n, n, hold);
    return rc == 1;
}

/* Called before taking the lease. Only an already measured writer can
 * offer a hint. A losing racer still queues normally. */
static void window_announce(void) {
    U64 need = window_request(window_limit(CAP), window_mib(window_peak));
    if (!turns || warm.proven || solo || !window_large(window_limit(CAP), need)) return;
    window_hint = AUTO_OPEN("return-size");
    if (window_lock(window_hint, 0, need, 1) != 1) window_close(&window_hint);
}

static U64 window_peer(U64 limit) {
    AutoFile hint = AUTO_OPEN("return-size");
    if (!FILE_OK(hint)) return 0;
    U64 lo = 0, hi = limit;
    while (lo < hi) {
        U64 mid = (lo + hi) / 2;
        int rc = window_lock(hint, mid, 1, 0);
        if (rc < 0) { lo = 0; break; }
        if (rc) hi = mid;
        else lo = mid+1;
    }
    window_close(&hint);
    return lo;
}

/* Only the controller can add a cache, at an exclusive, drained handoff.
 * The owner of a new grant may remove any and all old caches. A signal
 * never gives the caller authority to open or unmap somebody else's VA. */
static int window_recall(U64 fit) {
    AutoFile ledger = AUTO_OPEN("return-space");
    if (!FILE_OK(ledger)) return 0;
    U64 limit = window_limit(CAP);
    int ok = window_edge(ledger, limit, fit, 0);
    if (!ok) {
        AutoFile request = AUTO_OPEN("return-recall");
        if (FILE_OK(request) && acquire(request, 1, 1)) {
            /* An acknowledgement is the exclusive probe itself. Never
             * treat an elapsed timeout as a successful reclamation. */
            for (unsigned i = 0; i < 1500; ++i) {
                int rc = window_lock(ledger, 0, auto_window_max, 0);
                if (rc) { ok = rc == 1; break; }
                Sleep(5);
            }
        }
        window_close(&request);
    }
    window_close(&ledger);
    return ok;
}

static void window_admit(int retry) {
    U64 need = window_request(window_limit(CAP), window_mib(window_peak));
    int returning = !retry && !seat && FILE_OK(window_hint);
    window_close(&window_hint);
    window_close(&window_signal);
    window_close(&window_space);
    window_allowance = 0;
    window_fast = 0;
    if (!window_limit(CAP)) return;
    if (returning && window_recall(need)) {
        window_allowance = need << 20;
        window_fast = 1;
    } else if (!returning) {
        window_recall(window_limit(CAP));
    }
}

/* Serialize the reservation against actual, rounded device_charge under
 * heap. An opaque grow spends no speculative credit. */
static void window_growth(size_t extra) {
    if (automatic && window_allowance && !window_fits(window_allowance, charge, extra)) {
        window_recall(window_limit(CAP));
        window_allowance = 0;
    }
}

static void window_observe(void) {
    if (automatic && charge > window_peak) window_peak = charge;
}
