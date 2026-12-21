/* In a launcher-owned loopback server only, wait at the return from recv.
 * Never inspect the client, request, or result buffer. The controller can
 * checkpoint an idle process and see the demand counter before resuming it.
 * This deliberately does not support static binaries, io_uring or TLS proxies. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <dlfcn.h>
#include <errno.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static _Atomic uint32_t *gate;
static uint16_t port;
static pid_t child;
static ssize_t (*real_recv)(int, void *, size_t, int);
static ssize_t (*real_recvfrom)(int, void *, size_t, int, struct sockaddr *, socklen_t *);
static ssize_t (*real_recvmsg)(int, struct msghdr *, int);

__attribute__((constructor)) static void install(void) {
    real_recv = dlsym(RTLD_NEXT, "recv");
    real_recvfrom = dlsym(RTLD_NEXT, "recvfrom");
    real_recvmsg = dlsym(RTLD_NEXT, "recvmsg");
    char *value = getenv("NVSB_ACTIVITY_FD"), *number = getenv("NVSB_ACTIVITY_PORT");
    if (!value || !number || !real_recv || !real_recvfrom || !real_recvmsg) _exit(125);
    int fd = atoi(value);
    port = htons(atoi(number));
    child = getpid();
    gate = mmap(NULL, 16, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (gate == MAP_FAILED) _exit(125);
    close(fd);
    unsetenv("NVSB_ACTIVITY_FD");
    unsetenv("NVSB_ACTIVITY_PORT");
    unsetenv("LD_PRELOAD");
    atomic_store(gate + 2, 1);
}

static ssize_t ready(int fd, ssize_t size) {
    int saved = errno;
    struct sockaddr_storage local;
    socklen_t len = sizeof local;
    if (size > 0 && gate && child == getpid() &&
        !getsockname(fd, (struct sockaddr *)&local, &len) &&
        ((local.ss_family == AF_INET && ((struct sockaddr_in *)&local)->sin_port == port) ||
         (local.ss_family == AF_INET6 && ((struct sockaddr_in6 *)&local)->sin6_port == port))) {
        atomic_fetch_add(gate + 1, 1);
        while (atomic_load(gate)) {
            struct timespec delay = {0, 10000000};
            nanosleep(&delay, NULL);
        }
    }
    errno = saved;
    return size;
}

ssize_t recv(int fd, void *buf, size_t n, int flags) {
    return ready(fd, real_recv(fd, buf, n, flags));
}
ssize_t recvfrom(int fd, void *buf, size_t n, int flags, struct sockaddr *src, socklen_t *len) {
    return ready(fd, real_recvfrom(fd, buf, n, flags, src, len));
}
ssize_t recvmsg(int fd, struct msghdr *msg, int flags) {
    return ready(fd, real_recvmsg(fd, msg, flags));
}
