/* Link this unmodified client against the target system's dynamic libcudart.
 * It calls only ordinary allocation APIs. Inspect the actual pointer type and
 * check every byte of GPU output after the timed interval. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

extern int cudaMalloc(void **, size_t);
extern int cudaFree(void *);
extern int cudaMemset(void *, int, size_t);
extern int cudaMemcpy(void *, const void *, size_t, int);
extern int cudaDeviceSynchronize(void);
extern int cudaPointerGetAttributes(void *, const void *);

#define CHECK(call) do { int rc = (call); if (rc) { fprintf(stderr, "%s failed (%d)\n", #call, rc); exit(1); } } while (0)
static double seconds(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + 1e-9 * t.tv_nsec;
}
static int probe(size_t size) {
    void *ptr = NULL;
    unsigned char *host = malloc(size);
    if (!host) exit(1);
    CHECK(cudaMalloc(&ptr, size));
    int attributes[64] = {0};
    CHECK(cudaPointerGetAttributes(attributes, ptr));
    memset(host, 37, size);
    CHECK(cudaMemcpy(ptr, host, size, 1));
    CHECK(cudaDeviceSynchronize());
    double start = seconds();
    for (int k = 0; k < 16; ++k)
        CHECK(cudaMemset(ptr, k + 1, size));
    CHECK(cudaDeviceSynchronize());
    double elapsed = seconds() - start;
    CHECK(cudaMemcpy(host, ptr, size, 2));
    for (size_t i = 0; i < size; ++i) if (host[i] != 16) exit(2);
    CHECK(cudaFree(ptr));
    free(host);
    printf("{\"bytes\":%zu,\"type\":%d,\"write_ms\":%.3f}\n", size, attributes[0], elapsed * 1000);
    return attributes[0];
}
int main(void) {
    if (probe((1u << 20) - 1) != 2) return 3;
    int kind = probe(128u << 20);
    fflush(stdout);
    return kind == 2 || kind == 3 ? 0 : 4;
}
