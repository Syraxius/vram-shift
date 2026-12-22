/* Drive the actual Windows admission code with deterministic interleavings.
 * Event callbacks substitute for work entering while the gate is open. */
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "%d: %s\n", __LINE__, #x); abort(); } } while (0)
#define CUDAAPI
#define CUDA(x) CHECK((x) == CUDA_SUCCESS)
enum { CUDA_SUCCESS, CUDA_ERROR_NOT_READY, FAILURE, CU_EVENT_DISABLE_TIMING };
typedef uint64_t U64;
typedef int CUresult;
typedef void *CUcontext, *CUevent;
static int gate, capture_guard, calls, captures, incompatible, incomplete, running;
static int probing, changed, clock_ms;
#define PROBE_MS 8
typedef struct { int QuadPart; } LARGE_INTEGER;
static void QueryPerformanceFrequency(LARGE_INTEGER *v) { v->QuadPart = 1000; }
static void QueryPerformanceCounter(LARGE_INTEGER *v) { v->QuadPart = clock_ms; }
static void Sleep(int ms) { CHECK(!gate && probing); clock_ms += ms; }
static void WakeAllConditionVariable(int *v) { CHECK(gate && running && !probing); ++*v; }
static size_t count;
static U64 submissions;
static CUcontext context, submission_context;
static int depth, creates, records, queries, inject, result;
static CUcontext current;
static int second;
static void fault(const char *why, int rc) { (void)why; (void)rc; abort(); }
static void hold_residency(const char *why) { CHECK(why); incompatible = 1; }
static int incomplete_mapping(void) { CHECK(gate && !calls); return incomplete; }
static void AcquireSRWLockExclusive(int *lock) { CHECK(!(*lock)++); }
static int TryAcquireSRWLockExclusive(int *lock) {
    if (*lock) return 0;
    AcquireSRWLockExclusive(lock);
    return 1;
}
static void ReleaseSRWLockExclusive(int *lock) { CHECK((*lock)-- == 1); }
static CUresult real_CtxPushCurrent(CUcontext ctx) {
    CHECK(!gate && running && ctx && !depth);
    if (inject == 6) return FAILURE;
    current = ctx;
    depth++;
    return CUDA_SUCCESS;
}
static CUresult real_CtxPopCurrent(CUcontext *p) {
    CHECK(depth-- == 1);
    *p = current;
    return CUDA_SUCCESS;
}
static CUresult real_EventCreate(CUevent *p, unsigned flags) {
    CHECK(!gate && running && capture_guard && flags == CU_EVENT_DISABLE_TIMING);
    creates++;
    if (inject == 7) return FAILURE;
    *p = current == &second ? &second : &creates;
    return CUDA_SUCCESS;
}
static CUresult record(CUcontext ctx, CUevent event) {
    CHECK(!gate && capture_guard && running && ctx == current && event == (ctx==&second ? &second : &creates));
    records++;
    if (inject == 8) return FAILURE;
    if (inject == 1) submissions++; /* admission and completion during record */
    return CUDA_SUCCESS;
}
static CUresult real_EventQuery(CUevent event) {
    CHECK(!gate && !capture_guard && running && (event == &creates || event == &second));
    CHECK(depth && current && (current==&second)==(event==&second));
    queries++;
    if (event == &second && inject == 10) return CUDA_ERROR_NOT_READY;
    if (event == &second && inject == 11) submissions++;
    if (inject == 2) submissions++; /* read-only submission, no mutation */
    if (inject == 3) calls++;
    if (inject == 4) incompatible++;
    if (inject == 5) incomplete++;
    if (inject == 9 && queries < 4) return CUDA_ERROR_NOT_READY;
    return result;
}

#include "../experiment/safe_point.h"
#include "../experiment/group_pause.h"

static void reset(void) {
    gate = running = 1;
    calls = captures = incompatible = incomplete = inject = result = 0;
    count = submissions = 1;
    context = submission_context = &context;
    marker = marker_context = NULL;
    pending_marker = creates = records = queries = 0;
    record_context = record;
    CHECK(!depth && !capture_guard);
}

static void attempt(int expect) {
    CHECK(try_pause() == expect);
    CHECK(gate && !capture_guard && !probing && running != expect);
    CHECK(depth == (expect && count));
    if (depth) {
        CUcontext popped;
        CUDA(real_CtxPopCurrent(&popped));
    }
}

int main(void) {
    reset();
    calls = 1; attempt(0); calls = 0;
    captures = 1; attempt(0); captures = 0;
    incomplete = 1; attempt(0); incomplete = 0;
    CHECK(!creates && !incompatible);
    capture_guard = 1;
    CHECK(!try_pause() && gate && running && !creates);
    capture_guard = 0;
    result = CUDA_ERROR_NOT_READY;
    for (int i = 0; i < 10; ++i) attempt(0);
    CHECK(creates == 1 && records == 1 && queries == PROBE_MS + 10 && changed == 10);
    submissions++; /* CPU unblocks the in-flight graph */
    attempt(0);
    CHECK(records == 2);
    result = CUDA_SUCCESS;
    attempt(1);
    CHECK(records == 2 && creates == 1);
    running = 1;
    attempt(1);
    CHECK(records == 3); /* no reuse of a committed event on the next turn */
    for (int i = 1; i <= 8; ++i) {
        reset();
        inject = i;
        attempt(0);
        CHECK(incompatible == (i == 4 || i >= 6));
        if (i <= 2) {
            inject = 0;
            attempt(1);
            CHECK(records == 2);
        }
    }
    reset(); inject = 9; attempt(1);
    CHECK(queries == 4 && records == 1);
    reset(); result = FAILURE; attempt(0);
    CHECK(incompatible);
    reset(); record_context = NULL; attempt(0);
    CHECK(incompatible && !records);
    reset(); submission_context = &calls; attempt(0);
    CHECK(incompatible && !records);
    reset(); context = NULL; count = 0; attempt(1);
    CHECK(records == 1); /* work can outlive the last mapped allocation */
    reset(); context = submission_context = NULL; count = submissions = 0; attempt(1);
    CHECK(!records);
    reset();
    observe_context(context);
    observe_context(&second);
    observe_context(context);
    CHECK(context_count == 2);
    inject = 10;
    CHECK(!try_group_pause() && running && !depth && records == 2);
    CHECK(!try_group_pause() && running && !depth && records == 2);
    inject = 11;
    CHECK(!try_group_pause() && running && !depth); // second device raced
    inject = 0;
    CHECK(try_group_pause() && !running && !depth && records == 4);
    CHECK(gate && !capture_guard && !probing && !incompatible);
    return 0;
}
