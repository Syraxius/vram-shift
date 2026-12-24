/* The same drain, copy, unmap, verified restore and open transitions as an
 * explicit launch. Only the control thread acquires/releases the OS lease.
 * No command stream, borrowed handles or transport timeout in automatic mode. */
#include "auto_zero.h"
#include "auto_shadow.h"

static int owns_lease, active_pause;
static U64 active_since;
static int rested;
static int auto_supported(void) {
    HMODULE lib = GetModuleHandleW(L"nvcuda.dll");
    typedef CUresult (CUDAAPI *CountFn)(int *);
    typedef CUresult (CUDAAPI *SizeFn)(size_t *, CUdevice);
    CountFn devices = (CountFn)(void *)GetProcAddress(lib, "cuDeviceGetCount");
    SizeFn total = (SizeFn)(void *)GetProcAddress(lib, "cuDeviceTotalMem_v2");
    int n = 0;
    size_t physical = 0;
    if (!devices || !total || devices(&n) || n != 1 || total(&physical, 0) || !physical)
        return 0;
    capacity = physical;
    /* Use four copy workers with two slots each. Exact verification stays
       enabled and the upload + readback pool still fits in 32 MiB. */
    _Static_assert(TRANSFER_SLOTS == 4 && MAX_SLOTS == 8, "automatic copy lanes");
    _Static_assert(2 * MAX_SLOTS * TILE_BYTES == auto_pool_bytes, "automatic transfer budget");
    fast_save = 1;
    prefetch_banks = 1;
    chunk_bytes = TILE_BYTES;
    return 1;
}

static int restore_fits(void) {
    size_t available = 0, total = 0;
    CUcontext popped;
    if (!context || real_CtxPushCurrent(context) != CUDA_SUCCESS) return 0;
    CUresult rc = real_MemGetInfo(&available, &total);
    CUDA(real_CtxPopCurrent(&popped));
    if (popped != context || rc != CUDA_SUCCESS || !warm_fits(&warm, total, available)) return 0;
    uint64_t spare = available - warm.peak - auto_margin / 2;
    if (scratch_left > spare) scratch_left = spare;
    return 1;
}

static void reopen_idle_windows(void) {
    if (count) {
        CUcontext popped;
        CUDA(real_CtxPopCurrent(&popped));
        if (popped != context) fault("idle-context", -1);
    }
    running = 1;
    WakeAllConditionVariable(&changed);
}

/* Called immediately after try_pause with the admission gate closed.
 * No host reservation, copy or unmap is needed for the preflight. */
static int probe_idle_windows(void) {
    if (initial_idle.tried || !first_writer()) return 0;
    WarmSample early = {0};
    size_t available = 0, total = 0;
    int quiet = GetTickCount64() - last >= auto_idle_ms[0];
    if (count && quiet && real_MemGetInfo(&available, &total) == CUDA_SUCCESS)
        observe_warm(&early, total, available, charge);
    if (!begin_idle_probe(&initial_idle, early, 1, quiet, submissions, GetTickCount64())) return 0;
    reopen_idle_windows();
    return 1;
}

static void next_automatic(int phase, char *line, size_t cap) {
    const char *op = NULL;
    U64 id = epoch, parked_at = 0;
    if (phase == PARKED || phase == RETRY) {
        if (owns_lease) {
            if (phase == PARKED && auto_release[owns_lease + 2 * (phase == PARKED)]) {
                show_state("parked", bytes >> 20);
                signal_interest(&warm);
                while (!end_turn()) Sleep(100);
                owns_lease = 0;
                parked_at = GetTickCount64();
            } else {
                /* No second grant during an incomplete restore. */
                room_for_growth();
                show_state("retrying", bytes >> 20);
                Sleep(500);
            }
        }
        if (!owns_lease) {
            if (!turns) show_state("ready", 0);
            WaitForSingleObject(wake, INFINITE);
            if (turns) {
                U64 elapsed = GetTickCount64() - parked_at;
                rested = elapsed >= auto_quiet_ms;
                if (elapsed < 20) Sleep(20 - (DWORD)elapsed);
            }
            show_state("waiting", bytes >> 20);
            while (!(owns_lease = take_turn())) Sleep(100);
            if (!turns && !auto_supported()) {
                /* Device placement outside the scope of a single-card
                   session. Keep native allocations and never unmap them. */
                hold_residency("automatic mode needs one visible GPU");
                show_state("bypassed", 0);
                end_turn();
                AcquireSRWLockExclusive(&gate);
                running = 1;
                WakeAllConditionVariable(&changed);
                ReleaseSRWLockExclusive(&gate);
                ExitThread(0);
            }
            show_state("restoring", bytes >> 20);
        }
        op = "restore";
        id++;
    } else if (phase == RESTORED && auto_open[owns_lease + 2 * (phase == RESTORED)]) {
        finish_admission();
        ++turns;
        active_since = GetTickCount64();
        show_state("active", bytes >> 20);
        op = "open";
    } else if (phase == DRAINED) {
        show_state("saving", bytes >> 20);
        op = "copy";
    } else if (phase == COPIED) op = "unmap";
    else if (phase == ACTIVE) {
        size_t reported = SIZE_MAX;
        int cached = turns > 1;
        for (;;) {
            Sleep(50);
#ifdef VRAMSHIFT_FIXED_INPUT
            fixed_release();
#endif
            if (incompatible) {
                show_state("resident", 0);
                /* Opaque allocations can still be in use. Hold the lease
                   until process exit. Never guess when they become safe. */
                ExitThread(0);
            }
            if (TryAcquireSRWLockShared(&heap)) {
                size_t used = bytes >> 20;
                ReleaseSRWLockShared(&heap);
                if (reported != used) show_state("active", used);
                reported = used;
            }
            /* During runtime initialization the GPU can be quiet while the
               loader is still on the CPU. Do not spend a standby probe
               until the heap has a measurable working set. */
            int regular = ordinary_waiter();
            int interest_now = reported != SIZE_MAX && reported && joining();
            int waiting = regular || interest_now;
            if (cached && auto_trim[(phase == ACTIVE) + 2 * !waiting +
                    4 * (GetTickCount64() - active_since >= auto_cache_ms)] &&
                TryAcquireSRWLockExclusive(&heap)) {
                /* The control thread is the only phase writer. Keep the
                   active app's heap stable while retiring idle copies. */
                discard_shadows(blocks, count);
                cached = 0;
                ReleaseSRWLockExclusive(&heap);
            }
            if (!waiting) {
                initial_idle.sample = (WarmSample){0};
                /* Only this thread writes sample. Serialize cancellation
                   with the growth latch under the admission gate. */
                if (active_probe.sample.peak) {
                    AcquireSRWLockExclusive(&gate);
                    active_probe = (ActiveProbe){0};
                    ReleaseSRWLockExclusive(&gate);
                }
                continue;
            }
            AcquireSRWLockExclusive(&gate);
            U64 now = GetTickCount64();
            int idle = !calls && now - last >= auto_idle_ms[2 * rested];
            active_pause = both && active_due(regular, interest_now, idle, now);
            ReleaseSRWLockExclusive(&gate);
            if (active_pause || (!active_probe.sample.peak && auto_demand_due[regular + 2 * interest_now +
                    4 * (now - active_since >= quantum) + 8 * idle])) break;
        }
        op = "pause";
    }
    if (!op) fault("automatic-phase", phase);
    snprintf(line, cap, "%s %llu", op, id);
}
