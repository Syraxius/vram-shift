/* Opt-in admission for ordinary Linux CUDA applications. A client without
 * a guarded CUDA entry path keeps its turn until it exits. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>
#include "auto_native.h"

#ifdef VRAMSHIFT_LIVE
#include "linux_gate.h"
#include "warm_linux.h"

enum { RUNNING, LOCKED, PARKED };
typedef int (*operation)(int, void *);

static int call(unsigned i, void *arg) {
    operation fn = api[i].target;
    return fn ? fn(getpid(), arg) : 801;
}

static int state(void) {
    int value = -1;
    int rc = call(I_cuCheckpointProcessGetState, &value);
    return rc == DEINITIALIZED ? -DEINITIALIZED : rc ? -1 : value;
}

static int supported(void) {
    int cards = 0;
    int (*count)(int *) = api[I_cuDeviceGetCount].target;
    int (*mem)(size_t *, int) = api[I_cuDeviceTotalMem_v2].target;
    size_t total = 0;
    return count && mem && !count(&cards) && cards == 1 && !mem(&total, 0) && total &&
        api[I_cuCheckpointProcessLock].target && api[I_cuCheckpointProcessCheckpoint].target &&
        api[I_cuCheckpointProcessRestore].target && api[I_cuCheckpointProcessUnlock].target &&
        state() == RUNNING;
}

static int memory_available(void) {
    int (*mem)(size_t *, int) = api[I_cuDeviceTotalMem_v2].target;
    size_t total = 0, kib = 0;
    if (!mem || mem(&total, 0) || !total) return 0;
    FILE *f = fopen("/proc/meminfo", "re");
    if (!f) return 0;
    char buf[256];
    while (fgets(buf, sizeof buf, f))
        if (sscanf(buf, "MemAvailable: %zu kB", &kib) == 1) break;
    fclose(f);
    return kib > total / 1024 + (2u << 20);
}

static int waiting(void) {
    return ordinary_waiter() || joining();
}

static void reopen(int preserve_idle) {
    pthread_mutex_lock(&gate);
    if (!preserve_idle) activity = now_ms();
    closed = requested = 0;
    open_readers();
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&gate);
}

static void *scheduler(void *unused) {
    (void)unused;
    depth = 1; /* Only this thread operates the driver's checkpoint API. */
    int owns = 1, rested = 0, ordinary_drain = 0;
    uint64_t start = now_ms();
    for (;;) {
        usleep(20000);
        int regular = ordinary_waiter(), interest_now = joining();
        pthread_mutex_lock(&gate);
        /* Do not qualify an empty CUDA context while the CPU is still
           loading the client. Real queue demand is always honored. */
        interest_now = interest_now && sized_allocation;
        int touched = reader_activity();
        uint64_t now = now_ms();
        if (touched) activity = now;
        int idle = now - activity >= auto_idle_ms[1 + 2 * rested];
        int active = both && active_due(regular, interest_now, idle, now);
        /* A returning call refreshes activity as it finishes a drain.
           Keep an already-due ordinary handoff while demand persists.
           A speculative drain can never give it an early turn. */
        requested = (closed && ordinary_drain && regular) || active ||
            (auto_demand_due[regular + 2 * interest_now +
            4 * (now - start >= quantum) + 8 * idle] && !active_probe.sample.peak);
        if (!active && initial_idle.sample.peak && now - initial_idle.at < auto_quiet_ms) requested = 0;
        ordinary_drain = requested && regular;
        if (!regular && !interest_now) initial_idle.sample = (WarmSample){0};
        if (pinned) {
            pthread_mutex_unlock(&gate);
            break;
        }
        /* A CUDA return may have fenced the last reader for the previous
           poll. Do not convert a cancelled active probe into a checkpoint. */
        if (closed && !requested) {
            pthread_mutex_unlock(&gate);
            reopen(1);
            continue;
        }
        close_if_safe();
        if (!closed) {
            pthread_mutex_unlock(&gate);
            continue;
        }
        pthread_mutex_unlock(&gate);
        if (!supported()) {
            reopen(0);
            break;
        }
        if (!memory_available() || !waiting()) {
            initial_idle = (IdleProbe){ .tried = 1 };
            reopen(0);
            usleep(250000);
            continue;
        }
        /* NVML must run before the lock, but a busy driver can retry
           several times on one lease. Commit just the released sample. */
        WarmSample candidate = {0};
        if (active) {
            /* We hold both slots. No checkpoint or release is permitted
               by this path. Check for allocation growth under the fence,
               then let traffic resume between the two observations. */
            initial_idle = (IdleProbe){ .tried = 1 };
            candidate = active_prior(&active_probe);
            sample_linux(&candidate);
            unsigned result = active_step(&active_probe, candidate, still_requested(), now_ms());
            if (result != VALIDATE_ACTIVE) {
                if (result == REFUSE_ACTIVE) decline_offer();
                reopen(1);
                continue;
            }
        } else if (may_sample()) {
            /* A fast reader could have entered between the activity poll
               and its fence. Check the final touch after every stripe has
               drained. Slow calls update activity under the gate. */
            int initial = first_writer() && !reader_activity();
            candidate = idle_prior(&initial_idle, warm, initial, activity, now_ms());
            sample_linux(&candidate);
            int quiet = now_ms() - activity >= auto_idle_ms[1];
            if (!initial_idle.tried && begin_idle_probe(&initial_idle, candidate,
                                                       initial, quiet, activity, now_ms())) {
                /* Keep the previous activity stamp. It is already at least
                   one idle interval old, so even a same-tick call changes it. */
                reopen(1);
                continue;
            }
        }
        unsigned action = active ? INVITE : standby_action(candidate.proven);
        if (action == STAY) {
            decline_offer();
            reopen(1);
            continue;
        }
        int invite = action == INVITE;
        if (!invite) show_state("saving", 0);
        struct { uint32_t ms, reserved; uint64_t padding[7]; } args = { .ms = 500 };
        int rc = call(I_cuCheckpointProcessLock, &args);
        int busy = rc == 600 || rc == 909; /* NOT_READY or TIMEOUT while draining */
        int locked = !rc && state() == LOCKED;
        int keep = invite && locked;
        int saved = locked && !keep && !call(I_cuCheckpointProcessCheckpoint, NULL) && state() == PARKED;
        if (auto_release[owns + 2 * saved]) signal_interest(&candidate);
        if (auto_release[owns + 2 * saved] && end_turn()) {
            owns = 0;
            warm = candidate;
            uint64_t parked_at = now_ms();
            show_state("parked", 0);
            pthread_mutex_lock(&gate);
            while (!pending) pthread_cond_wait(&changed, &gate);
            pthread_mutex_unlock(&gate);
            show_state("waiting", 0);
            uint64_t elapsed = now_ms() - parked_at;
            rested = elapsed >= auto_quiet_ms;
            if (elapsed < 30) usleep((30 - elapsed) * 1000);
            while (!(owns = take_turn())) usleep(250000);
            show_state("restoring", 0);
        } else {
            withdraw_interest();
        }
        /* Lock/checkpoint failures can also leave the driver locked.
         * Recover under the lease. Never admit work on an unknown state. */
        for (;;) {
            int s = state();
            if (s == PARKED && !call(I_cuCheckpointProcessRestore, NULL)) s = state();
            if (s == LOCKED && !call(I_cuCheckpointProcessUnlock, NULL)) s = state();
            if (s == -DEINITIALIZED) {
                /* Runtime destructors can call us after CUDA has shut down.
                 * Return its terminal error without touching old streams. */
                pthread_mutex_lock(&gate);
                ended = 1;
                pthread_cond_broadcast(&changed);
                pthread_mutex_unlock(&gate);
                return NULL;
            }
            if (auto_open[owns + 2 * (s == RUNNING)]) break;
            if (s == PARKED) room_for_growth();
            show_state("retrying", 0);
            usleep(250000);
        }
        if (keep) {
            /* The same confirmed lock/drain and verified unlock as a
               checkpoint, with all mappings still resident. NVML may
               only run after returning to RUNNING. */
            WarmSample checked = candidate;
            sample_linux(&checked);
            if (!checked.proven || checked.total != candidate.total ||
                checked.peak != candidate.peak || (active && !still_requested()) ||
                !share_here(&candidate))
                decline_offer();
            reopen(0);
            show_state("active", 0);
            continue;
        }
        if (active) {
            /* An optional failed drain must not reset the quantum or
               permanently disable ordinary scheduling. */
            decline_offer();
            reopen(1);
            continue;
        }
        recheck_after_unlock();
        finish_admission();
        if (saved) ++turns;
        start = now_ms();
        reopen(0);
        if (!saved && !busy) break;
        show_state("active", 0);
        if (busy) usleep(250000);
    }
    show_state("resident", 0);
    return NULL;
}
#endif

static void after_fork(void) {
#ifdef VRAMSHIFT_LIVE
    child = 1;
#endif
    detach_files();
}

__attribute__((visibility("default"))) int InitializeInjection(void) {
    if (automatic) return 1;
    if (getenv("NVSB_ACTIVITY_FD") || getenv("LD_PRELOAD") || !registration()) goto skip;
    /* CUDA init may precede fork. A child must not prolong the parent's
       lease. Keep the handler's own library mapped until process exit. */
    if (!dlopen(getenv("CUDA_INJECTION64_PATH"), RTLD_LAZY | RTLD_NOLOAD | RTLD_NODELETE) ||
        pthread_atfork(NULL, NULL, after_fork)) goto skip;
    show_state("waiting", 0);
    if (!take_turn()) goto skip;
    ++turns;
    show_state("active", 0);
#ifdef VRAMSHIFT_LIVE
    pthread_t worker;
    if (depth && !pthread_create(&worker, NULL, scheduler, NULL)) pthread_detach(worker);
    else show_state("resident", 0);
#endif
    return 1;
skip:
    automatic = 0;
    detach_files();
    return 1;
}
