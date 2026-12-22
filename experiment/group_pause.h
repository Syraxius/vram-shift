/* A split model must drain every observed context at one submission
 * generation. New calls race only the sample, never a committed pause.
 * Appending to contexts[] under gate is safe while probing its old prefix. */
#define MAX_CONTEXTS 64
static CUcontext contexts[MAX_CONTEXTS];
static CUevent events[MAX_CONTEXTS];
static size_t context_count;
static U64 group_generation;
static int group_pending;

static void observe_context(CUcontext ctx) {
    if (!ctx) return;
    for (size_t i = 0; i < context_count; i++) if (contexts[i] == ctx) return;
    if (context_count == MAX_CONTEXTS) hold_residency("too many CUDA contexts");
    else contexts[context_count++] = ctx;
}

static int try_group_pause(void) {
    if (!pause_candidate()) return 0;
    size_t n = context_count;
    if (!n && !submissions && !count) { running = 0; return 1; }
    if (!n || !record_context) { hold_residency("missing context completion"); return 0; }
    if (!TryAcquireSRWLockExclusive(&capture_guard)) return 0;
    U64 generation = submissions;
    probing = !group_pending || generation != group_generation;
    ReleaseSRWLockExclusive(&gate);
    CUresult rc = CUDA_SUCCESS;
    LARGE_INTEGER start, frequency, now;
    QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&start);
    if (probing) {
        for (size_t i = 0; i < n; ++i) {
            rc = real_CtxPushCurrent(contexts[i]);
            if (rc != CUDA_SUCCESS) break;
            if (!events[i]) rc = real_EventCreate(&events[i], CU_EVENT_DISABLE_TIMING);
            if (rc == CUDA_SUCCESS) rc = record_context(contexts[i], events[i]);
            CUcontext popped;
            CUDA(real_CtxPopCurrent(&popped));
            if (popped != contexts[i]) fault("group-context", -1);
            if (rc != CUDA_SUCCESS) break;
        }
        group_generation = generation;
        group_pending = rc == CUDA_SUCCESS;
    }
    ReleaseSRWLockExclusive(&capture_guard);
    // The controller thread has no default CUDA context. Query each
    // marker in its recording context, sharing a single deadline.
    for (size_t i = 0; i < n && rc == CUDA_SUCCESS; ++i) {
        rc = real_CtxPushCurrent(contexts[i]);
        if (rc != CUDA_SUCCESS) break;
        for (;;) {
            rc = real_EventQuery(events[i]);
            if (rc != CUDA_ERROR_NOT_READY || !probing) break;
            QueryPerformanceCounter(&now);
            if (now.QuadPart-start.QuadPart >= frequency.QuadPart * PROBE_MS / 1000) break;
            Sleep(1);
        }
        CUcontext popped;
        CUDA(real_CtxPopCurrent(&popped));
        if (popped != contexts[i]) fault("group-query-context", -1);
    }
    AcquireSRWLockExclusive(&gate);
    probing = 0;
    if (rc != CUDA_ERROR_NOT_READY) {
        group_pending = 0;
        if (rc != CUDA_SUCCESS) hold_residency("group completion probe failed");
    }
    unsigned index = (rc == CUDA_SUCCESS) + 2u * (generation == submissions && n == context_count)
        + 4u * pause_candidate();
    if (seal_gate[index]) {
        running = 0;
        return 1; // No context left on the stack. Each block pushes its own.
    }
    WakeAllConditionVariable(&changed);
    return 0;
}
