/*
 * Windows lab only. The launcher passes anonymous pipes to explicitly selected new
 * processes. Application I/O is independent of the residency protocol.
 * Supported envelope: CUDA:0, one context, ordinary allocations, legacy ABI.
 */
#include <windows.h>
#include <shellapi.h>
#include <cuda.h>
#include <cudaTypedefs.h>
#ifndef NVSB_BENCH
#include <MinHook.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>

#ifdef NVSB_INFERENCE
/* Separate full-model qualification build. Only for the local test harness. */
static size_t capacity = (size_t)20 << 30;
#define CAP capacity
#define MAX_BLOCKS 4096
#else
#define CAP ((size_t)96 << 20)
#define MAX_BLOCKS 256
#endif
typedef unsigned long long U64;
typedef struct {
    CUdeviceptr ptr;
    size_t request, span;
    unsigned char *snapshot;
    int pinned, skip, valid, readonly;
    U64 generation;
#ifdef NVSB_APP
    CUmemGenericAllocationHandle handle;
    int direct, released, accessible;
#endif
} Block;
static Block blocks[MAX_BLOCKS];
static size_t count, charge, bytes, gran;
static size_t pinned_bytes, pin_limit;
static int extended_reports, fast_save, incremental;
static size_t copied_bytes;
static U64 mutations;
enum TransferMode { SERIAL, VECTOR, STAGED, PARALLEL };
static enum TransferMode transfer_mode = PARALLEL;
static CUcontext context;
static HANDLE input, output;
static SRWLOCK gate = SRWLOCK_INIT, heap = SRWLOCK_INIT;
static CONDITION_VARIABLE changed = CONDITION_VARIABLE_INIT;
static unsigned calls;
static int running, requested, test_pressure;
static volatile LONG captures, incompatible;

static void hold_residency(const char *reason) {
    if (!InterlockedExchange(&incompatible, 1)) {
        fprintf(stderr, "VRAMShift: cannot park (%s)\n", reason);
        fflush(stderr);
    }
}

static U64 epoch, last, submissions, queries;
static volatile LONG64 graphs;
static const CUmemAllocationProp prop = {
    .type = CU_MEM_ALLOCATION_TYPE_PINNED,
    .location = { .type = CU_MEM_LOCATION_TYPE_DEVICE, .id = 0 }
};

static void send_line(const char *s) {
    DWORD written;
    DWORD n = (DWORD)strlen(s);
    if (!WriteFile(output, s, n, &written, NULL) || written != n) _Exit(71);
}

/* Test processes only. No success message follows an uncertain driver result. */
static _Noreturn void fault(const char *what, int code) {
#ifdef NVSB_BENCH
    fprintf(stderr, "CUDA failure at %s: %d\n", what, code);
    fflush(stderr);
    _Exit(70);
#else
    char msg[256];
    snprintf(msg, sizeof msg, "fault %s %d\n", what, code);
    send_line(msg);
    _Exit(70);
#endif
}
#define CUDA(call) do { CUresult rc_ = (call); if (rc_ != CUDA_SUCCESS) fault(#call, rc_); } while (0)
#define MH(call) do { MH_STATUS ms_ = (call); if (ms_ != MH_OK) fault(#call, ms_); } while (0)

static PFN_cuGetProcAddress query;
static void *entry(const char *name, int version) {
    CUdriverProcAddressQueryResult status;
    void *fn = NULL;
    CUDA(query(name, &fn, version, CU_GET_PROC_ADDRESS_LEGACY_STREAM, &status));
    if (!fn || status != CU_GET_PROC_ADDRESS_SUCCESS) fault(name, status);
    return fn;
}

#define PLAIN(X) \
 X(CtxGetCurrent,4000) X(CtxGetDevice,2000) X(CtxPushCurrent,4000) X(CtxPopCurrent,4000) \
 X(MemAllocHost,3020) X(MemFreeHost,2000) X(StreamCreate,2000) X(StreamQuery,2000) X(StreamDestroy,4000) X(StreamSynchronize,2000) \
 X(CtxSynchronize,2000) X(MemGetAllocationGranularity,10020) X(MemAddressReserve,10020) \
 X(MemAddressFree,10020) X(MemCreate,10020) X(MemMap,10020) X(MemRelease,10020) \
 X(MemSetAccess,10020) X(MemUnmap,10020) X(MemRetainAllocationHandle,11000)
#define TRACKED(X) \
 X(MemAlloc,3020) X(MemFree,3020) X(MemGetInfo,3020) \
 SUBMIT(X)
#define SUBMIT(X) \
 X(LaunchKernel,4000) X(LaunchKernelEx,11060) X(GraphLaunch,10000) \
 X(Memcpy,4000) X(MemcpyAsync,4000) \
 X(MemcpyHtoD,3020) X(MemcpyHtoDAsync,3020) X(MemcpyDtoH,3020) X(MemcpyDtoHAsync,3020) \
 X(MemcpyDtoD,3020) X(MemcpyDtoDAsync,3020) X(Memcpy2D,3020) X(Memcpy2DAsync,3020) \
 X(Memcpy3D,3020) X(Memcpy3DAsync,3020) X(MemsetD8,3020) X(MemsetD8Async,3020) \
 X(MemsetD16,3020) X(MemsetD16Async,3020) X(MemsetD32,3020) X(MemsetD32Async,3020)
#define DECLARE(name,v) static PFN_cu##name real_##name;
PLAIN(DECLARE)
TRACKED(DECLARE)

#include "transfer.h"

/* Only the separately compiled profiling DLL times API calls. The normal
 * build has no per-call clock, logging or extra environment switches. */
#ifdef NVSB_COSTS
static volatile LONG64 gate_ticks, context_ticks, snapshot_ticks, map_ticks,
    release_ticks, query_ticks, poll_ticks, transfer_ticks;
static LONG64 tick(void) {
    LARGE_INTEGER now;
    QueryPerformanceCounter(&now);
    return now.QuadPart;
}
#define START(var) LONG64 var = tick()
#define END(var, counter) InterlockedAdd64(&counter##_ticks, tick() - var)
static void print_costs(void) {
    LARGE_INTEGER freq;
    QueryPerformanceFrequency(&freq);
    fprintf(stderr, "VRAMSHIFT_COSTS %lld %lld %lld %lld %lld %lld %lld %lld %lld %llu %llu\n",
        freq.QuadPart, gate_ticks, context_ticks, snapshot_ticks, map_ticks,
        release_ticks, query_ticks, poll_ticks, transfer_ticks, submissions, queries);
    fflush(stderr);
}
#else
#define START(var) ((void)0)
#define END(var,counter) ((void)0)
#endif

static void begin_call(int may_write) {
    START(entry_time);
    AcquireSRWLockExclusive(&gate);
    END(entry_time, gate);
    while (!running) {
        if (!requested) {
            requested = 1;
            send_line("need\n");
        }
        if (!SleepConditionVariableSRW(&changed, &gate, INFINITE, 0)) fault("wait", GetLastError());
    }
#ifdef NVSB_APP
    START(context_time);
    /* Catch a context change on submissions even before a second allocator call. */
    static CUcontext first;
    CUcontext current = NULL;
    if (real_CtxGetCurrent(&current) != CUDA_SUCCESS || (first && current && first != current))
        hold_residency("submission context");
    if (current && !first) first = current;
    END(context_time, context);
#endif
    calls++;
    if (may_write && !++mutations) fault("mutation-wrap", -1);
    submissions++;
    ReleaseSRWLockExclusive(&gate);
}

static void enter(void) { begin_call(1); }

static void leave(void) {
    START(exit_time);
    AcquireSRWLockExclusive(&gate);
    last = GetTickCount64();
    if (--calls == 0) WakeAllConditionVariable(&changed);
    ReleaseSRWLockExclusive(&gate);
    END(exit_time, gate);
}

#ifdef NVSB_APP
#define THREAD_WRAP(name, signature, args) \
 static PFN_cu##name thread_##name; \
 static CUresult CUDAAPI per_thread_##name signature { \
     enter(); CUresult result = thread_##name args; leave(); return result; \
 }
#else
#define THREAD_WRAP(name, signature, args)
#endif
#define WRAP(name, signature, args) \
 THREAD_WRAP(name, signature, args) \
 static CUresult CUDAAPI track_##name signature { \
     enter(); CUresult result = real_##name args; leave(); return result; \
 }
WRAP(LaunchKernel,(CUfunction f,unsigned x,unsigned y,unsigned z,unsigned a,unsigned b,unsigned c,
                  unsigned m,CUstream s,void **p,void **e),(f,x,y,z,a,b,c,m,s,p,e))
WRAP(LaunchKernelEx,(const CUlaunchConfig *config,CUfunction f,void **p,void **e),(config,f,p,e))
THREAD_WRAP(GraphLaunch,(CUgraphExec g,CUstream s),(g,s))
static CUresult CUDAAPI track_GraphLaunch(CUgraphExec g, CUstream s) {
    enter();
    CUresult rc = real_GraphLaunch(g, s);
    if (rc == CUDA_SUCCESS) InterlockedIncrement64(&graphs);
    leave();
    return rc;
}
#define COPY(name,dst,src) \
 WRAP(name,(dst d,src p,size_t n),(d,p,n)) \
 WRAP(name##Async,(dst d,src p,size_t n,CUstream s),(d,p,n,s))
COPY(Memcpy,CUdeviceptr,CUdeviceptr)
COPY(MemcpyDtoD,CUdeviceptr,CUdeviceptr)
COPY(MemcpyHtoD,CUdeviceptr,const void *)
/* Device-to-host reads cannot mutate a private device mapping. */
#define READ_WRAP(name, signature, args) \
 static CUresult CUDAAPI track_##name signature { \
     begin_call(0); CUresult result = real_##name args; leave(); return result; \
 }
READ_WRAP(MemcpyDtoH,(void *d,CUdeviceptr p,size_t n),(d,p,n))
READ_WRAP(MemcpyDtoHAsync,(void *d,CUdeviceptr p,size_t n,CUstream s),(d,p,n,s))
THREAD_WRAP(MemcpyDtoH,(void *d,CUdeviceptr p,size_t n),(d,p,n))
THREAD_WRAP(MemcpyDtoHAsync,(void *d,CUdeviceptr p,size_t n,CUstream s),(d,p,n,s))
COPY(MemsetD8,CUdeviceptr,unsigned char)
COPY(MemsetD16,CUdeviceptr,unsigned short)
COPY(MemsetD32,CUdeviceptr,unsigned int)
WRAP(Memcpy2D,(const CUDA_MEMCPY2D *p),(p))
WRAP(Memcpy2DAsync,(const CUDA_MEMCPY2D *p,CUstream s),(p,s))
WRAP(Memcpy3D,(const CUDA_MEMCPY3D *p),(p))
WRAP(Memcpy3DAsync,(const CUDA_MEMCPY3D *p,CUstream s),(p,s))

#ifdef NVSB_APP
/* Unknown allocation lifetimes cannot be parked. Preserve the worker and
   report the hold to its supervisor. A blocked row can still be stopped. */
#define HOLD(name, version, signature, args) \
    static PFN_cu##name thread_##name; \
    static CUresult CUDAAPI per_thread_##name signature { \
        enter(); hold_residency("cu" #name); \
        CUresult rc = thread_##name args; leave(); return rc; \
    } \
    static PFN_cu##name original_##name; \
    static CUresult CUDAAPI hold_##name signature { \
        enter(); hold_residency("cu" #name); \
        CUresult rc = original_##name args; leave(); return rc; \
    }
HOLD(MemAllocAsync,11020,(CUdeviceptr *p,size_t n,CUstream s),(p,n,s))
HOLD(MemAllocFromPoolAsync,11020,(CUdeviceptr *p,size_t n,CUmemoryPool pool_,CUstream s),(p,n,pool_,s))
HOLD(MemAllocManaged,6000,(CUdeviceptr *p,size_t n,unsigned f),(p,n,f))
HOLD(LaunchHostFunc,10000,(CUstream s,CUhostFn f,void *p),(s,f,p))
HOLD(StreamAddCallback,5000,(CUstream s,CUstreamCallback f,void *p,unsigned flags),(s,f,p,flags))
/* Per-thread stream capture is held conservatively for the lifetime
   of the process. Ordinary per-thread submissions go through the gate. */
static PFN_cuStreamBeginCapture thread_StreamBeginCapture;
static CUresult CUDAAPI per_thread_StreamBeginCapture(CUstream s, CUstreamCaptureMode mode) {
    enter();
    hold_residency("per-thread capture");
    CUresult rc = thread_StreamBeginCapture(s, mode);
    leave();
    return rc;
}
static PFN_cuStreamBeginCapture original_StreamBeginCapture;
static PFN_cuStreamEndCapture original_StreamEndCapture;
static CUresult CUDAAPI hold_StreamBeginCapture(CUstream s, CUstreamCaptureMode mode) {
    enter();
    CUresult rc = original_StreamBeginCapture(s, mode);
    if (rc == CUDA_SUCCESS) InterlockedIncrement(&captures);
    leave();
    return rc;
}
static CUresult CUDAAPI hold_StreamEndCapture(CUstream s, CUgraph *graph) {
    enter();
    CUresult rc = original_StreamEndCapture(s, graph);
    if (rc != CUDA_SUCCESS || InterlockedDecrement(&captures) < 0) hold_residency("incomplete capture");
    leave();
    return rc;
}
#endif

static CUresult map_block(Block *b) {
    CUmemGenericAllocationHandle h;
    const CUmemAccessDesc access = { .location = prop.location, .flags = CU_MEM_ACCESS_FLAGS_PROT_READWRITE };
    CUresult rc = real_MemCreate(&h, b->span, &prop, 0);
    if (rc != CUDA_SUCCESS) return rc;
    rc = real_MemMap(b->ptr, b->span, 0, h, 0);
    CUDA(real_MemRelease(h));
    if (rc != CUDA_SUCCESS) return rc;
    rc = real_MemSetAccess(b->ptr, b->span, &access, 1);
    if (rc != CUDA_SUCCESS) CUDA(real_MemUnmap(b->ptr, b->span));
    return rc;
}

static void drop_snapshot(Block *b) {
    if (b->pinned) {
        CUDA(real_MemFreeHost(b->snapshot));
        pinned_bytes -= b->request;
    } else free(b->snapshot);
}

static CUresult make_snapshot(Block *b) {
    size_t n = b->request;
    if (pin_limit && n <= pin_limit - pinned_bytes) {
        CUresult host_rc = real_MemAllocHost((void **)&b->snapshot, n);
        if (host_rc == CUDA_SUCCESS) {
            b->pinned = 1;
            pinned_bytes += n;
        } else if (host_rc != CUDA_ERROR_OUT_OF_MEMORY) return host_rc;
    }
    if (!b->pinned) b->snapshot = malloc(n);
    if (!b->snapshot) return CUDA_ERROR_OUT_OF_MEMORY;
    return CUDA_SUCCESS;
}

#ifdef NVSB_APP
#include "app_vmm.h"
#else
#define incomplete_mapping() 0
#define split_backing() ((void)0)
#define join_backing() ((void)0)
#endif

static CUresult allocate(CUdeviceptr *ptr, size_t n) {
    if (!ptr || !n) return CUDA_ERROR_INVALID_VALUE;
    CUcontext current;
    CUdevice device;
    CUDA(real_CtxGetCurrent(&current));
    CUDA(real_CtxGetDevice(&device));
    if (!current || device != 0 || (context && context != current)) {
        hold_residency("allocation context");
        return CUDA_ERROR_NOT_SUPPORTED;
    }
    if (!gran) CUDA(real_MemGetAllocationGranularity(&gran, &prop, CU_MEM_ALLOC_GRANULARITY_MINIMUM));
    if (!gran || gran > CAP || n > CAP - charge || count == MAX_BLOCKS) return CUDA_ERROR_OUT_OF_MEMORY;
    size_t span = ((n + gran - 1) / gran) * gran;
    if (span > CAP - charge) return CUDA_ERROR_OUT_OF_MEMORY;
    Block b = { .request = n, .span = span };
    START(snap_time);
    CUresult host = make_snapshot(&b);
    END(snap_time, snapshot);
    if (host != CUDA_SUCCESS) return host;
    START(map_time);
    CUresult rc = real_MemAddressReserve(&b.ptr, span, 0, 0, 0);
    if (rc == CUDA_SUCCESS) {
        rc = map_block(&b);
        if (rc != CUDA_SUCCESS) CUDA(real_MemAddressFree(b.ptr, span));
    }
    END(map_time, map);
    if (rc != CUDA_SUCCESS) { drop_snapshot(&b); return rc; }
    context = current;
    charge += span;
    bytes += n;
    blocks[count++] = b;
    *ptr = b.ptr;
    return CUDA_SUCCESS;
}

static CUresult CUDAAPI track_MemAlloc(CUdeviceptr *ptr, size_t n) {
    enter();
    AcquireSRWLockExclusive(&heap);
    CUresult rc = allocate(ptr, n);
    ReleaseSRWLockExclusive(&heap);
    leave();
    return rc;
}

static CUresult CUDAAPI track_MemFree(CUdeviceptr ptr) {
    enter();
    AcquireSRWLockExclusive(&heap);
    size_t i = 0;
    START(release_time);
    while (i < count && blocks[i].ptr != ptr) i++;
    CUresult rc = CUDA_SUCCESS;
#ifdef NVSB_APP
    if (i < count && blocks[i].direct) rc = CUDA_ERROR_INVALID_VALUE;
    else
#endif
    if (i == count) rc = real_MemFree(ptr);
    else {
        Block b = blocks[i];
        CUDA(real_CtxSynchronize());
        CUDA(real_MemUnmap(b.ptr, b.span));
        CUDA(real_MemAddressFree(b.ptr, b.span));
        drop_snapshot(&b);
        charge -= b.span;
        bytes -= b.request;
        blocks[i] = blocks[--count];
        if (!count && pool.chunk) pool_destroy();
    }
    END(release_time, release);
    ReleaseSRWLockExclusive(&heap);
    leave();
    return rc;
}

static CUresult CUDAAPI track_MemGetInfo(size_t *available, size_t *total) {
    START(query_time);
    CUresult rc = real_MemGetInfo(available, total);
    if (rc == CUDA_SUCCESS && available && total) {
        AcquireSRWLockExclusive(&heap);
        *total = CAP;
        *available = CAP - charge;
        queries++;
        ReleaseSRWLockExclusive(&heap);
    }
    END(query_time, query);
    return rc;
}

/* Only the control thread maps or unmaps during handoffs. GPU calls wait
 * until the broker has accepted the restoration. Each next stage requires
 * a matching command and a completed preceding stage. */
static void report(const char *name) {
    char line[256];
    AcquireSRWLockShared(&heap);
    size_t num = count, saved = bytes, span = charge;
#ifdef NVSB_APP
    reclaimable(&num, &saved, &span);
#endif
    snprintf(line, sizeof line, "%s %llu %zu %zu %zu %llu %llu %llu %llu\n",
             name, epoch, num, saved, span, submissions, queries, GetTickCount64() - last, (U64)graphs);
#ifdef NVSB_APP
    if (extended_reports) {
        size_t n = strlen(line) - 1;
        snprintf(line+n, sizeof(line)-n, " %zu %zu %zu\n", charge, pinned_bytes,
                 !strcmp(name, "copied") ? copied_bytes : 0);
    }
#endif
    ReleaseSRWLockShared(&heap);
    send_line(line);
}

/* Roll back every newly mapped block on pressure. The authoritative
 * snapshots and virtual reservations survive a retry of the same grant. */
static void unmap_checked(Block *b) {
    CUDA(real_MemUnmap(b->ptr, b->span));
    CUmemGenericAllocationHandle probe;
    CUresult rc = real_MemRetainAllocationHandle(&probe, (void *)(uintptr_t)b->ptr);
    if (rc == CUDA_SUCCESS) {
        CUDA(real_MemRelease(probe));
        fault("mapping-still-present", -1);
    }
    if (rc != CUDA_ERROR_INVALID_VALUE && rc != CUDA_ERROR_NOT_FOUND) fault("mapping-probe", rc);
}

static void save_serial(void) {
    for (size_t i = 0; i < count; i++)
        if (!blocks[i].skip) CUDA(real_MemcpyDtoH(blocks[i].snapshot, blocks[i].ptr, blocks[i].request));
}

static int map_all(void) {
    for (size_t i = 0; i < count; i++) {
        CUresult rc;
        if (test_pressure && i == 1) {
            test_pressure = 0;
            rc = CUDA_ERROR_OUT_OF_MEMORY;
        } else rc = map_block(&blocks[i]);
        if (rc == CUDA_ERROR_OUT_OF_MEMORY) {
            while (i) unmap_checked(&blocks[--i]);
            return 0;
        }
        if (rc != CUDA_SUCCESS) fault("restore-map", rc);
    }
    return 1;
}

static void upload_serial(void) {
    for (size_t i = 0; i < count; i++)
        CUDA(real_MemcpyHtoD(blocks[i].ptr, blocks[i].snapshot, blocks[i].request));
    CUDA(real_CtxSynchronize());
}

static VOID CALLBACK copy_lane(PTP_CALLBACK_INSTANCE instance, PVOID arg, PTP_WORK work) {
    (void)instance; (void)work;
    CUDA(real_CtxPushCurrent(context));
    size_t lane = (size_t)arg;
    if (lane < TRANSFER_SLOTS) pipeline(lane);
    else save_lane(lane - TRANSFER_SLOTS);
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
}

static void parallel_copy(int saving) {
    PTP_WORK workers[TRANSFER_SLOTS - 1];
    for (size_t i = 0; i < TRANSFER_SLOTS - 1; ++i) {
        workers[i] = CreateThreadpoolWork(copy_lane, (void *)(i + (saving ? TRANSFER_SLOTS : 0)), NULL);
        if (!workers[i]) {
            while (i) CloseThreadpoolWork(workers[--i]);
            if (saving) save_serial(); else pipeline(TRANSFER_SLOTS);
            return;
        }
    }
    for (size_t i = 0; i < TRANSFER_SLOTS - 1; ++i) SubmitThreadpoolWork(workers[i]);
    if (saving) save_lane(TRANSFER_SLOTS - 1); else pipeline(TRANSFER_SLOTS - 1);
    for (size_t i = 0; i < TRANSFER_SLOTS - 1; ++i) {
        WaitForThreadpoolWorkCallbacks(workers[i], FALSE);
        CloseThreadpoolWork(workers[i]);
    }
}

static void save_snapshot(void) {
    copied_bytes = 0;
    if (!count) return;
    for (size_t i = 0; i < count; ++i) {
        Block *b = blocks+i;
#ifdef NVSB_APP
        unsigned state = !!b->valid + 2 * !!b->readonly + 4 * (b->generation == mutations);
        b->skip = incremental && reusable[state];
#else
        b->skip = 0;
#endif
        if (!b->skip) copied_bytes += b->request;
    }
    if (fast_save && copied_bytes >= chunk_bytes * TRANSFER_SLOTS && pool_init())
        parallel_copy(1);
    else save_serial();
    CUDA(real_CtxSynchronize());
    for (size_t i = 0; i < count; ++i) {
        blocks[i].valid = 1;
        blocks[i].generation = mutations;
    }
}

static int restore(void) {
    if (!count) return 1;
    CUDA(real_CtxPushCurrent(context));
    /* Map first so a failed allocation never races an in-flight upload. */
    int mapped = map_all();
    if (mapped) {
        if (transfer_mode >= STAGED && pool_init()) {
            if (transfer_mode == PARALLEL && bytes >= pool.chunk * TRANSFER_SLOTS) parallel_copy(0);
            else pipeline(TRANSFER_SLOTS);
            CUDA(real_CtxSynchronize());
        } else {
            upload_serial();
            verify_serial(transfer_mode != SERIAL);
        }
        const CUmemAccessDesc access = { .location = prop.location, .flags = CU_MEM_ACCESS_FLAGS_PROT_READ };
        for (size_t i = 0; i < count; ++i)
            if (blocks[i].readonly) CUDA(real_MemSetAccess(blocks[i].ptr, blocks[i].span, &access, 1));
    }
    CUcontext popped;
    CUDA(real_CtxPopCurrent(&popped));
    return mapped;
}

static void park(void) {
    for (size_t i = 0; i < count; i++) unmap_checked(&blocks[i]);
    if (count) {
        CUcontext popped;
        CUDA(real_CtxPopCurrent(&popped));
    }
}

static DWORD WINAPI control(void *arg) {
    (void)arg;
    enum { PARKED, RETRY, RESTORED, ACTIVE, DRAINED, COPIED } phase = PARKED;
    fast_save = getenv("NVSB_LAB_SAVE") != NULL;
    incremental = getenv("NVSB_LAB_DELTA") != NULL;
    extended_reports = getenv("NVSB_REPORT_V2") != NULL;
    send_line("ready\n");
    for (;;) {
        char line[80], op[16] = {0}, extra;
        size_t len = 0;
        for (;;) {
            char ch;
            DWORD got;
            if (!ReadFile(input, &ch, 1, &got, NULL) || got != 1) _Exit(71);
            if (ch == '\n') break;
            if (len >= sizeof(line)-1) fault("length", -1);
            line[len++] = ch;
        }
        line[len] = 0;
        U64 id = 0;
        unsigned keep_mib = 0;
        if (strchr(line, '-')) fault("protocol", -1);
        if (sscanf(line, "%15[a-z] %llu%c", op, &id, &extra) != 2) {
            if (!extended_reports || strcmp(op, "pause") ||
                sscanf(line, "pause %llu %u%c", &id, &keep_mib, &extra) != 2 ||
                keep_mib > 20480) fault("protocol", -1);
        }
        AcquireSRWLockExclusive(&gate);
        if (!strcmp(op, "restore") &&
            ((phase == PARKED && id > epoch) || (phase == RETRY && id >= epoch))) {
            epoch = id;
            START(restore_time);
            int success = restore();
            END(restore_time, transfer);
            if (success) {
                phase = RESTORED;
                report("restored");
            } else {
                phase = RETRY;
                report("pressure");
            }
        } else if (epoch != id) fault("epoch", -1);
        else if (!strcmp(op, "open") && phase == RESTORED) {
            phase = ACTIVE;
            running = 1;
            requested = 0;
            last = GetTickCount64();
            WakeAllConditionVariable(&changed);
            report("opened");
            join_backing();
        } else if (!strcmp(op, "status") && phase == ACTIVE) {
            START(poll_time);
            report(incompatible ? "blocked" : "status");
            END(poll_time, poll);
#ifdef NVSB_COSTS
            print_costs();
#endif
        } else if (!strcmp(op, "pause") && phase == ACTIVE) {
            running = 0;
            U64 until = GetTickCount64() + 15000;
            while (calls && !incompatible && !captures && GetTickCount64() < until)
                SleepConditionVariableSRW(&changed, &gate, 50, 0);
            if (calls || incompatible || captures || incomplete_mapping()) {
                running = 1;
                requested = 0;
                WakeAllConditionVariable(&changed);
                report(incompatible ? "blocked" : "busy");
                ReleaseSRWLockExclusive(&gate);
                continue;
            }
            if (count) {
                CUDA(real_CtxPushCurrent(context));
                CUDA(real_CtxSynchronize());
                split_backing();
#ifdef NVSB_APP
                retain_backing((size_t)keep_mib << 20);
#endif
                if (!count) {
                    CUcontext popped;
                    CUDA(real_CtxPopCurrent(&popped));
                }
            }
            phase = DRAINED;
            report("drained");
        } else if (!strcmp(op, "copy") && phase == DRAINED) {
            START(save_time);
            save_snapshot();
            END(save_time, transfer);
            phase = COPIED;
            report("copied");
        } else if (!strcmp(op, "unmap") && phase == COPIED) {
            park();
            phase = PARKED;
            report("parked");
        } else fault("transition", -1);
        ReleaseSRWLockExclusive(&gate);
    }
}

#ifndef NVSB_BENCH
static int allowed(void) {
    int argc;
    LPWSTR *args = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!args) return 0;
    const wchar_t *base = wcsrchr(args[0], L'\\');
    base = base ? base + 1 : args[0];
    int ok = 0;
#ifdef NVSB_APP
    // The launcher explicitly supplies one absolute executable path for a
    // fresh CUDA child. Never activate for a wrapper's unrelated descendants.
    WCHAR expected[32768], actual[32768];
    DWORD n = GetEnvironmentVariableW(L"NVSB_APP_TARGET", expected, 32768);
    DWORD m = GetModuleFileNameW(NULL, actual, 32768);
    ok = n && n < 32768 && m == n && !_wcsicmp(expected, actual) && !_wcsicmp(base,
         wcsrchr(actual, L'\\') ? wcsrchr(actual, L'\\') + 1 : actual);
#elif defined(NVSB_INFERENCE)
    if (argc > 10 && !_wcsicmp(base, L"python.exe") && !wcscmp(args[1], L"-B") &&
        !wcscmp(args[2], L"main.py") && !wcscmp(args[3], L"--listen") &&
        !wcscmp(args[4], L"127.0.0.1") && !wcscmp(args[5], L"--port") &&
        !wcscmp(args[7], L"--disable-all-custom-nodes") &&
        !wcscmp(args[8], L"--disable-api-nodes") &&
        !wcscmp(args[9], L"--disable-cuda-malloc") &&
        !wcscmp(args[10], L"--disable-auto-launch")) ok = 1;
    if (argc > 6 && !_wcsicmp(base, L"llama-server.exe") && !wcscmp(args[1], L"-m") &&
        !wcscmp(args[2], L"Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf") && !wcscmp(args[3], L"--host") &&
        !wcscmp(args[4], L"127.0.0.1") && !wcscmp(args[5], L"--port")) ok = 1;
#else
    if (argc == 3 && !_wcsicmp(base, L"python.exe") && !wcscmp(args[1], L"-B")) {
        const wchar_t *script = wcsrchr(args[2], L'\\');
        ok = script && !wcscmp(script + 1, L"live_client.py");
    }
    if (argc > 6 && !_wcsicmp(base, L"llama-server.exe") && !wcscmp(args[1], L"-m") &&
        !wcscmp(args[2], L"nvsb-micro.gguf") && !wcscmp(args[3], L"--host") &&
        !wcscmp(args[4], L"127.0.0.1") && !wcscmp(args[5], L"--port")) ok = 1;
#endif
    LocalFree(args);
    return ok;
}

__declspec(dllexport) int InitializeInjection(void) {
    static LONG initialized;
    const char *rd = getenv("NVSB_READ"), *wr = getenv("NVSB_WRITE");
    if (!rd || !wr || !allowed()) return 0;
    if (InterlockedExchange(&initialized, 1)) return 1;
#ifdef NVSB_INFERENCE
    const char *budget = getenv("NVSB_CAP_MIB");
    if (budget) {
        if (strlen(budget) > 5 || strspn(budget, "0123456789") != strlen(budget)) return 0;
        unsigned long mib = strtoul(budget, NULL, 10);
        if (mib < 256 || mib > 20480) return 0;
        capacity = (size_t)mib << 20;
    }
#endif
    test_pressure = getenv("NVSB_LAB_PRESSURE") != NULL;
    /* Default to pageable snapshots with a 32 MiB pinned scratch pool.
       Explicit per-process opt-in for machines with sufficient physical RAM. */
    const char *limit = getenv("NVSB_PINNED_MIB");
    if (limit && *limit && strspn(limit, "0123456789") == strlen(limit)) {
        unsigned long mib = strtoul(limit, NULL, 10);
        if (mib <= (CAP >> 20)) pin_limit = (size_t)mib << 20;
    }
    input = (HANDLE)(uintptr_t)strtoull(rd, NULL, 10);
    output = (HANDLE)(uintptr_t)strtoull(wr, NULL, 10);
    if (GetFileType(input) != FILE_TYPE_PIPE || GetFileType(output) != FILE_TYPE_PIPE) return 0;
#ifdef NVSB_APP
    SetHandleInformation(input, HANDLE_FLAG_INHERIT, 0);
    SetHandleInformation(output, HANDLE_FLAG_INHERIT, 0);
    SetEnvironmentVariableW(L"CUDA_INJECTION64_PATH", NULL);
    SetEnvironmentVariableW(L"NVSB_APP_TARGET", NULL);
    SetEnvironmentVariableW(L"NVSB_READ", NULL);
    SetEnvironmentVariableW(L"NVSB_WRITE", NULL);
#endif
    query = (PFN_cuGetProcAddress)(void *)GetProcAddress(GetModuleHandleW(L"nvcuda.dll"), "cuGetProcAddress_v2");
    if (!query) fault("query", -1);
#define LOAD(n,v) real_##n = (PFN_cu##n)entry("cu" #n, v);
    PLAIN(LOAD)
    MH(MH_Initialize());
#define OBSERVE(n,v) MH(MH_CreateHook(entry("cu" #n, v), (void *)track_##n, (void **)&real_##n));
    TRACKED(OBSERVE)
#ifdef NVSB_APP
#define WATCH(n,v) MH(MH_CreateHook(entry("cu" #n, v), (void *)hold_##n, (void **)&original_##n))
    OBSERVE(MemCreate,10020)
    OBSERVE(MemMap,10020)
    OBSERVE(MemSetAccess,10020)
    OBSERVE(MemRelease,10020)
    OBSERVE(MemUnmap,10020)
    OBSERVE(MemRetainAllocationHandle,11000)
    WATCH(MemAllocManaged,6000);
    WATCH(MemAllocAsync,11020);
    WATCH(MemAllocFromPoolAsync,11020);
    WATCH(LaunchHostFunc,10000);
    WATCH(StreamAddCallback,5000);
    WATCH(StreamBeginCapture,10010);
    WATCH(StreamEndCapture,10000);
    /* Never replace a per-thread entry with a legacy trampoline. Some
       driver versions return one address for both modes. */
#define THREAD_HOOK(n,v) do { \
    CUdriverProcAddressQueryResult qr; void *fn = NULL; \
    CUDA(query("cu" #n, &fn, (v) < 7000 ? 7000 : (v), CU_GET_PROC_ADDRESS_PER_THREAD_DEFAULT_STREAM, &qr)); \
    if (!fn || qr != CU_GET_PROC_ADDRESS_SUCCESS) fault("per-thread-" #n, qr); \
    if (fn != entry("cu" #n, v)) \
        MH(MH_CreateHook(fn, (void *)per_thread_##n, (void **)&thread_##n)); \
} while (0);
    SUBMIT(THREAD_HOOK)
    THREAD_HOOK(MemAllocAsync,11020)
    THREAD_HOOK(MemAllocFromPoolAsync,11020)
    THREAD_HOOK(StreamAddCallback,5000)
    THREAD_HOOK(LaunchHostFunc,10000)
    THREAD_HOOK(StreamBeginCapture,10010)
    THREAD_HOOK(MemAllocManaged,6000)
#endif
    MH(MH_EnableHook(MH_ALL_HOOKS));
    HANDLE thread = CreateThread(NULL, 0, control, NULL, 0, NULL);
    if (!thread) fault("control-thread", GetLastError());
    CloseHandle(thread);
    return 1;
}
#endif
