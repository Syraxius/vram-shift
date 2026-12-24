/* CPU fixture for the automatic Linux worker. No CUDA library or GPU. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <unistd.h>
#include <stdatomic.h>
#include <string.h>

enum { RUNNING, LOCKED, PARKED };
static _Atomic int saves, state, attempts, syncing, holds, failures, captured, locks;
static int same_process(int pid) {
    if (pid != getpid()) abort();
    return 1;
}
int cuInit(unsigned flags) {
    (void)flags;
    void *gate = dlopen(getenv("CUDA_INJECTION64_PATH"), RTLD_NOW | RTLD_NOLOAD);
    int (*entry)(void) = dlsym(gate, "InitializeInjection");
    if (!entry || !entry()) abort();
    return 0;
}
int cuMemAlloc_v2(uint64_t *ptr, size_t bytes) { *ptr = bytes; return 0; }
int cuMemCreate(uint64_t *h, size_t n, void *p, uint64_t flags) {
    *h = n; return !p || flags;
}
int cuDeviceGetCount(int *cards) { *cards = 1; return 0; }
int cuDeviceTotalMem_v2(size_t *bytes, int card) { *bytes = 1048576; return card; }
int cuStreamBeginCapture_v2(void *s, unsigned mode) {
    (void)s;
    captured = 1;
    return mode;
}
int cuStreamEndCapture(void *s, void **g) {
    (void)s; (void)g;
    captured = 0;
    return 0;
}
int cuStreamSynchronize_ptsz(void *stream) {
    if (state != RUNNING) abort();
    syncing = 1;
    while (holds) usleep(1000);
    syncing = 0;
    return (int)(uintptr_t)stream;
}
static int unknown(void) { return 123; }
int cuGetProcAddress_v2(const char *name, void **out, int version, uint64_t flags, int *status) {
    if (!strcmp(name,"cuFutureKernel")) {
        *out = unknown;
        return 0;
    }
    if (strcmp(name,"cuStreamSynchronize") || version != 12080 || flags != 2) return 1;
    *out = cuStreamSynchronize_ptsz;
    *status = 0;
    return 0;
}
int cuCheckpointProcessGetState(int pid, int *out) {
    same_process(pid);
    if (state == PARKED && getenv("TEST_ENDED") && ++attempts > 1) return 4;
    *out = state;
    return 0;
}
static _Atomic int barrier, resume_lock;
int test_at_lock(void) { return barrier; }
void test_resume_lock(void) { resume_lock = 1; }
int cuCheckpointProcessLock(int pid, void *arg) {
    same_process(pid);
    if (!arg || syncing || captured || state != RUNNING) abort();
    if ((getenv("TEST_BUSY") || getenv("TEST_IDLE_BUSY") || getenv("TEST_JOIN_LOCK_BUSY")) && !locks++) return 600;
    state = LOCKED;
    if (getenv("TEST_JOIN_ACTIVE_CANCEL") || getenv("TEST_JOIN_ACTIVE_PRESSURE")) {
        barrier = 1;
        while (!resume_lock) usleep(1000);
    }
    return 0;
}
int cuCheckpointProcessCheckpoint(int pid, void *arg) {
    same_process(pid);
    if (arg || state != LOCKED) abort();
    ++saves;
    if (getenv("TEST_DENIED")) return 801;
    if (!getenv("TEST_FALSE_SUCCESS")) state = PARKED;
    return 0;
}
int cuCheckpointProcessRestore(int pid, void *arg) {
    same_process(pid);
    if (arg || state != PARKED) abort();
    if (!failures++ && !getenv("TEST_CLEAN_RESTORE")) return 2;
    state = LOCKED;
    return 0;
}
int cuCheckpointProcessUnlock(int pid, void *arg) {
    same_process(pid);
    if (arg || state != LOCKED) abort();
    state = RUNNING;
    return 0;
}
void test_hold(int x) { holds = x; }
int test_syncing(void) { return syncing; }
int test_saves(void) { return saves; }
int test_attempts(void) { return failures; }

/* In the first hardware trial, initializing NVML while the driver was
 * checkpointed re-entered CUDA and hung. Make this a deterministic error. */
static _Atomic int readings;
int cuDeviceGetPCIBusId(char *id, int len, int device) {
    if (state != RUNNING || device || len < 5) abort();
    strcpy(id, "fake");
    return 0;
}
int nvmlInit_v2(void) {
    if (state != RUNNING) abort();
    return 0;
}
int nvmlShutdown(void) { return 0; }
int nvmlDeviceGetCount_v2(unsigned *n) { *n = 1; return 0; }
int nvmlDeviceGetHandleByPciBusId_v2(const char *id, void **gpu) {
    if (strcmp(id, "fake")) abort();
    *gpu = (void *)&state;
    return 0;
}
int nvmlDeviceGetMemoryInfo(void *gpu, uint64_t *m) {
    if (state != RUNNING || gpu != (void *)&state) abort();
    ++readings;
    m[0] = 8ull << 30;
    m[1] = 5ull << 30;
    m[2] = 3ull << 30;
    int drift = getenv("TEST_IDLE_DRIFT") || getenv("TEST_JOIN_DRIFT") || getenv("TEST_JOIN_ACTIVE_DRIFT");
    if ((drift && readings > 1) || (getenv("TEST_JOIN_ACTIVE_LATE") && readings > 2)) {
        m[1] -= 1ull << 26;
        m[2] += 1ull << 26;
    }
    return getenv("TEST_NO_MONITOR") != NULL;
}
int test_readings(void) { return readings; }
