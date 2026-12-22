/* Only loaded for an opt-in single-GPU llama.cpp process. Observe actual
 * managed allocations, never rewrite an allocation or retain a data pointer.
 * CUDA remains solely responsible for migration and backing storage. */
#include "linux_activity.c"
#include <linux/futex.h>
#include <pthread.h>
#include <sys/syscall.h>

/* Word 3 is a one-request mailbox. One guardian per worker. */
enum { READY = 1, DRAIN = 2, FAILED = 3 };
static pthread_once_t runtime_once = PTHREAD_ONCE_INIT, service_once = PTHREAD_ONCE_INIT;
static int (*allocate)(void **, size_t, unsigned);
static int (*push)(void *);
static int (*synchronize)(void);

static void resolve_runtime(void) {
    /* ggml can open its CUDA backend with RTLD_LOCAL. Never load a different
       runtime or choose between two locally scoped CUDA installations. */
    allocate = dlsym(RTLD_NEXT, "cudaMallocManaged");
    if (allocate) return;
    void *a = dlopen("libcudart.so.12", RTLD_NOW | RTLD_NOLOAD);
    void *b = dlopen("libcudart.so.13", RTLD_NOW | RTLD_NOLOAD);
    if (!!a != !!b) allocate = dlsym(a ? a : b, "cudaMallocManaged");
}

static void *service(void *context) {
    if (!push(context)) {
        for (;;) {
            atomic_store(gate + 3, READY);
            uint32_t op;
            while ((op = atomic_load(gate + 3)) == READY) {
                if (syscall(SYS_futex, gate + 3, FUTEX_WAIT, READY, NULL, NULL, 0)
                        && errno != EAGAIN && errno != EINTR) goto fail;
            }
            if (op != DRAIN || !atomic_load(gate) || synchronize()) break;
        }
    }
fail:
    atomic_store(gate + 3, FAILED);
    return NULL;
}

static void start_service(void) {
    void *lib = dlopen("libcuda.so.1", RTLD_NOW | RTLD_NOLOAD);
    if (!lib) goto fail;
    int (*devices)(int *) = dlsym(lib, "cuDeviceGetCount");
    int (*attribute)(int *, int, int) = dlsym(lib, "cuDeviceGetAttribute");
    int (*current)(void **) = dlsym(lib, "cuCtxGetCurrent");
    push = dlsym(lib, "cuCtxPushCurrent_v2");
    synchronize = dlsym(lib, "cuCtxSynchronize");
    void *ctx = NULL;
    int count = 0, concurrent = 0;
    pthread_t thread;
    /* CU_DEVICE_ATTRIBUTE_CONCURRENT_MANAGED_ACCESS = 89. */
    if (devices && attribute && current && push && synchronize &&
        !devices(&count) && count == 1 && !attribute(&concurrent, 89, 0) &&
        concurrent == 1 && !current(&ctx) && ctx &&
        !pthread_create(&thread, NULL, service, ctx)) {
        pthread_detach(thread);
        return;
    }
fail:
    atomic_store(gate + 3, FAILED);
}

int cudaMallocManaged(void **ptr, size_t bytes, unsigned flags) {
    pthread_once(&runtime_once, resolve_runtime);
    if (!allocate) return 801; /* cudaErrorNotSupported */
    int rc = allocate(ptr, bytes, flags);
    if (!rc && gate && child == getpid() && flags == 1 && bytes >= (1u << 20))
        pthread_once(&service_once, start_service);
    return rc;
}
