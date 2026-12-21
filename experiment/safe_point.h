#include "eligible.h"

/* The control thread alone owns this event, for the lifetime of the single
 * supported CUDA context. The 12.3 build headers predate cuCtxRecordEvent.
 * No stream-only or blocking fallback can establish the same property. */
typedef CUresult (CUDAAPI *RecordContext)(CUcontext, CUevent);
static RecordContext record_context;
static CUevent marker;
static CUcontext marker_context;
static U64 marker_generation;
static int pending_marker;

static int pause_candidate(void) {
    /* API calls may be updating the heap. Examine it only when all have left. */
    return !calls && !captures && !incompatible && !incomplete_mapping();
}

/* Called with gate held. Return with it held. Only a successful attempt closes
 * admission. The caller keeps the context pushed for save/unmap if count > 0.
 * A graph can need later host submissions before it completes. Let them enter
 * after one bounded wait, then reject even a completed but stale event.
 * Never issue a context marker during stream capture: it can invalidate it. */
static int try_pause(void) {
    if (!pause_candidate()) return 0;
    CUcontext ctx = context ? context : submission_context;
    if (!ctx) {
        if (count || submissions) {
            hold_residency("unknown CUDA context");
            return 0;
        }
        running = 0; /* No intercepted activity yet. */
        return 1;
    }
    if (!record_context || (marker && marker_context != ctx) ||
        (submission_context && submission_context != ctx)) {
        hold_residency("context completion unavailable");
        return 0;
    }
    U64 generation = submissions;
    if (!TryAcquireSRWLockExclusive(&capture_guard)) return 0;
    /* A retry for the same outstanding work only queries. Give the
       producer time to submit a dependency between attempts. */
    probing = !pending_marker || marker_generation != generation;
    ReleaseSRWLockExclusive(&gate);

    LARGE_INTEGER start, frequency, now;
    QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&start);
    CUresult rc = real_CtxPushCurrent(ctx);
    int pushed = rc == CUDA_SUCCESS;
    if (pushed && !marker) {
        CUevent created;
        rc = real_EventCreate(&created, CU_EVENT_DISABLE_TIMING);
        if (rc == CUDA_SUCCESS) {
            marker = created;
            marker_context = ctx;
        }
    }
    /* Query the same marker on subsequent busy retries. Re-recording a new
       event every time can starve even an otherwise idle device. */
    if (rc == CUDA_SUCCESS && (!pending_marker || marker_generation != generation)) {
        rc = record_context(ctx, marker);
        pending_marker = rc == CUDA_SUCCESS;
        marker_generation = generation;
    }
    ReleaseSRWLockExclusive(&capture_guard);
    int waiting = 0;
    if (rc == CUDA_SUCCESS) {
        /* A single immediate query often misses the gap between sampler
           steps. Poll for a bounded interval with the admission lock free.
           The deadline never counts as evidence that the GPU is idle. */
        for (;;) {
            rc = real_EventQuery(marker);
            waiting = rc == CUDA_ERROR_NOT_READY;
            if (!waiting || !probing) break;
            QueryPerformanceCounter(&now);
            if (now.QuadPart - start.QuadPart >= frequency.QuadPart * PROBE_MS / 1000) break;
            Sleep(1);
        }
    }
    AcquireSRWLockExclusive(&gate);
    probing = 0;
    if (!waiting && rc != CUDA_SUCCESS) hold_residency("context completion probe failed");
    if (!waiting) pending_marker = 0;
    unsigned index = (rc == CUDA_SUCCESS) + 2u * (submissions == generation) + 4u * pause_candidate();
    int done = seal_gate[index];
    if (done) running = 0;
    else WakeAllConditionVariable(&changed);
    if (pushed && (!done || !count)) {
        /* Keep the gate available to applications if the attempt lost a race. */
        if (!done) ReleaseSRWLockExclusive(&gate);
        CUcontext popped;
        CUDA(real_CtxPopCurrent(&popped));
        if (popped != ctx) fault("probe-context", -1);
        if (!done) AcquireSRWLockExclusive(&gate);
    }
    return done;
}
