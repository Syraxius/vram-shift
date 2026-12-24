/* Optional experiment for two clients that already hold distinct slots.
 * No lease, memory reservation or command can be acquired here. Conflicts
 * in a seven-tick range signal recent graph traffic at the same priority.
 * Store no data. The kernel releases locks on process exit. */
#pragma once

enum PaceLock { PACE_PROBE, PACE_CLAIM, PACE_RELEASE };
enum PaceMode { PACE_IDLE, PACE_REFERENCE, PACE_TRIAL };
typedef struct {
    uint64_t last, poll, seen, start, cooldown;
    unsigned streak, count, base_count, base_ms;
    enum PaceMode mode;
} Pace;

static Pace pace;
static AutoFile hints = (AutoFile)-1;
static uint64_t mark;
static int disabled;

static void pace_close(void) {
    if (FILE_OK(hints)) AUTO_CLOSE(hints);
    hints = (AutoFile)-1;
    mark = 0;
    pace = (Pace){0};
    disabled = 0;
}

/* Nonblocking. Return 0 on success, 1 for a busy region, 2 on error.
 * A failed write or unlock ends this experiment for the current grant. */
static int pace_lock(AutoFile f, uint64_t n, unsigned length, enum PaceLock mode) {
#ifdef _WIN32
    OVERLAPPED p = {.Offset = (DWORD)n, .OffsetHigh = (DWORD)(n >> 32)};
    if (mode != PACE_RELEASE) {
        DWORD flags = LOCKFILE_FAIL_IMMEDIATELY | (mode == PACE_CLAIM ? LOCKFILE_EXCLUSIVE_LOCK : 0);
        if (!LockFileEx(f, flags, 0, length, 0, &p))
            return GetLastError() == ERROR_LOCK_VIOLATION ? 1 : 2;
        if (mode == PACE_CLAIM) return 0;
    }
    return UnlockFileEx(f, 0, length, 0, &p) ? 0 : 2;
#else
    struct flock p = {.l_type = mode == PACE_RELEASE ? F_UNLCK : mode == PACE_CLAIM ? F_WRLCK : F_RDLCK,
                      .l_whence = SEEK_SET, .l_start = (off_t)n, .l_len = length};
    if (fcntl(f, mode == PACE_PROBE ? F_OFD_GETLK : F_OFD_SETLK, &p) != 0) return 2;
    return mode == PACE_PROBE && p.l_type == F_WRLCK;
#endif
}

/* Count calls between polls, including time spent waiting. A good trial
 * has to deliver at least 5% more graph launches per wall second. This metric
 * estimates progress when successive graphs perform similar work. */
static int pace_faster(unsigned n, unsigned m, unsigned a, uint64_t b) {
    return n >= 6 && n <= 128 && m < 1024 && a >= pace_reference && a <= 512 &&
        b >= pace_trial && b <= 1024 && 105u * n * b <= 100u * m * a;
}

static int pace_poll(Pace *p, uint64_t ms) {
    if (ms < 32 || ms > UINT64_MAX - 3000) return 0;
    if (ms < p->last || ms - p->last > 85) {
        p->mode = PACE_IDLE;
        p->streak = 0;
    }
    p->last = ms;
    if (p->streak < 8) ++p->streak;
    if (p->streak < 8 || ms < p->cooldown) return 0;
    if (p->mode != PACE_IDLE && p->count < 1024) ++p->count;
    return ms >= p->poll;
}

static int pace_measure(Pace *p, uint64_t ms, int peer) {
    if (ms - p->seen > 2 * pace_window) p->mode = PACE_IDLE;
    if (peer) {
        p->seen = ms;
        if (p->mode == PACE_IDLE) {
            p->mode = PACE_REFERENCE;
            p->start = ms;
            p->count = 0;
        }
    }
    uint64_t elapsed = ms - p->start;
    if (p->mode == PACE_REFERENCE && elapsed >= pace_reference) {
        if (p->count < 6 || p->count > 128 || elapsed > 512) goto stop_trial;
        p->base_count = p->count;
        p->base_ms = (unsigned)elapsed;
        p->mode = PACE_TRIAL;
    } else if (p->mode == PACE_TRIAL && elapsed >= pace_trial) {
        if (!pace_faster(p->base_count, p->count, p->base_ms, elapsed)) goto stop_trial;
    } else return 1;
    p->start = ms;
    p->count = 0;
    return 1;

stop_trial:
    p->mode = PACE_IDLE;
    p->cooldown = ms + pace_cool;
    return 0;
}

/* Called with the local gate held. Only the caller can wait, once,
 * outside the gate. The full admission protocol runs after any wait. */
static unsigned pace_decide(uint64_t ms) {
    if ((seat != 1 && seat != 2) || solo || disabled || !pace_poll(&pace, ms)) return 0;
    if (!FILE_OK(hints)) {
        if (quantum == auto_quantum[0]) hints = AUTO_OPEN("graphs-low");
        else if (quantum == auto_quantum[2]) hints = AUTO_OPEN("graphs-high");
        else hints = AUTO_OPEN("graphs-normal");
        if (!FILE_OK(hints)) goto fail;
    }
    uint64_t tick = ms / pace_tick;
    uint64_t mine = seat == 1 ? 0 : pace_side, peer = seat == 1 ? pace_side : 0;
    int present = pace_lock(hints, peer + tick - 2, 7, PACE_PROBE);
    if (present == 2) goto fail;
    if (!pace_measure(&pace, ms, present)) return 0;
    int opposite = (ms / pace_window) % 2 != (unsigned)(seat-1);
    int clear = pace.mode == PACE_TRIAL && present && opposite && !ordinary_waiter();
    unsigned index = (pace.mode == PACE_TRIAL) + 2 * present + 4 * opposite + 8 * clear;
    unsigned delay = pace_candidate[index] ? pace_window - ms % pace_window : 0;
    uint64_t stamp = mine + (ms + delay) / pace_tick;
    if (stamp != mark) {
        if (mark && pace_lock(hints, mark, 1, PACE_RELEASE)) goto fail;
        if (pace_lock(hints, stamp, 1, PACE_CLAIM)) goto fail;
        mark = stamp;
    }
    pace.poll = ms + delay + 8;
    return delay;

fail:
    pace_close();
    disabled = 1;
    return 0;
}

#ifdef VRAMSHIFT_GRAPH_CROSSOVER
/* Measurement binary only. The harness sets one marker between bursts.
 * The active and control arms both read it at the first graph after a gap.
 * Record waits in disposable server logs without exposing request data. */
static unsigned pace_delay(uint64_t ms) {
    static uint64_t prior;
    static char wave, arm;
    if (!prior || ms - prior > 128) {
        char code[4];
        if (SETTING("graph-trial", code) && code[0] >= '1' && code[0] <= '8' &&
            (code[1] == 'A' || code[1] == 'B') && !code[2] && code[0] != wave) {
            pace_close();
            wave = code[0];
            arm = code[1];
            fprintf(stderr, "\nVSPACING %c%c 0\n", wave, arm);
        }
    }
    prior = ms;
    unsigned delay = arm == 'B' ? pace_decide(ms) : 0;
    if (delay) fprintf(stderr, "\nVSPACING %c%c %u\n", wave, arm, delay);
    return delay;
}
#else
#define pace_delay pace_decide
#endif
