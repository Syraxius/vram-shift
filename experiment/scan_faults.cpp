// Reproduce the accidental-error workload on synthetic stripes. With
// SCAN_CUDA, also compare the production kernel to a full scalar scan of
// every old miss, its unmodified stripe, and several boundary cases.
#undef NDEBUG
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <random>
#include "tile_scan.h"
#include "../tests/scan_reference.h"

using Word = uint32_t;
constexpr unsigned words = SCAN_UNIT / sizeof(Word);
constexpr unsigned lanes = 256;
using Stripe = std::array<Word, words>;
static_assert(sizeof(Tag) == 28 && sizeof(Stripe) == SCAN_UNIT);

static Tag reference(const Stripe &data, size_t size = SCAN_UNIT) {
    return reference_stripe(reinterpret_cast<const unsigned char *>(data.data()), size);
}

#ifdef SCAN_CUDA
#include <cuda.h>
#define CU(call) do { CUresult rc = (call); if (rc != CUDA_SUCCESS) { \
    std::fprintf(stderr, "%s failed (%d)\n", #call, int(rc)); std::abort(); } } while (0)
struct Device {
    CUcontext ctx;
    CUmodule mod;
    CUfunction fn;
    CUdeviceptr src, dst;
    unsigned checks = 0;
    Device() {
        CU(cuInit(0));
        int count = 0;
        CU(cuDeviceGetCount(&count));
        assert(count == 1);
        CUdevice gpu;
        CU(cuDeviceGet(&gpu, 0));
        CU(cuCtxCreate(&ctx, 0, gpu));
        CU(cuModuleLoadData(&mod, tile_ptx));
        CU(cuModuleGetFunction(&fn, mod, "scan"));
        CU(cuMemAlloc(&src, SCAN_UNIT * 2));
        CU(cuMemAlloc(&dst, sizeof(Tag) * 2));
    }
    void check(const Stripe &data, size_t size = SCAN_UNIT) {
        // First CTA gets the complete stripe. Second CTA exercises the tail
        // and the 28-byte output stride, including 4-byte aligned fields.
        CU(cuMemcpyHtoD(src, data.data(), SCAN_UNIT));
        CU(cuMemcpyHtoD(src + SCAN_UNIT, data.data(), size));
        size_t n = SCAN_UNIT + size;
        void *args[] = {&src, &n, &dst};
        CU(cuLaunchKernel(fn, 2, 1, 1, lanes, 1, 1, 0, nullptr, args, nullptr));
        Tag actual[2], expected[] = {reference(data), reference(data, size)};
        CU(cuMemcpyDtoH(actual, dst, sizeof(actual)));
        assert(!std::memcmp(actual, expected, sizeof(actual)));
        checks += 2;
    }
    ~Device() {
        CU(cuMemFree(src));
        CU(cuMemFree(dst));
        CU(cuModuleUnload(mod));
        CU(cuCtxDestroy(ctx));
        std::printf("PASS %u GPU stripe comparisons\n", checks);
    }
};
#else
struct Device { void check(const Stripe &, size_t = SCAN_UNIT) {} };
#endif

// Recompute the two affected lanes. An old match requires both rolling
// sums to match. Always run the full scalar check on a possible match.
struct Lane { Word a, b; };
static Lane lane(const Stripe &data, unsigned t) {
    Word a = t+1, b = 2166136261u;
    for (unsigned j = t; j < words; j += lanes) {
        a = (a ^ data[j])*16777619u;
        a ^= a >> 15;
        b = ((b + data[j]) ^ (4*j))*2246822519u;
        b ^= b >> 13;
    }
    return {a,b};
}

int main() {
    Device device;
    Stripe data{};
    device.check(data);
    data.fill(UINT32_MAX);
    for (size_t n : {1, 2, 3, 4, 1023, 1024, 1025, 65533, 65534, 65535, 65536})
        device.check(data, n);

    const char *names[] = {"single", "two random bits", "two adjacent bits",
                           "same bit in adjacent words", "swap", "replace"};
    unsigned attempts[6]{}, misses[6]{}, guarded[6]{};
    for (unsigned seed = 500; seed < 510; ++seed) {
        std::mt19937 rng(seed);
        for (unsigned sample = 0; sample < 1024; ++sample) {
            for (auto &word : data) word = rng();
            Lane base[lanes];
            for (unsigned t = 0; t < lanes; ++t) base[t] = lane(data,t);
            Tag original = reference(data);
            for (unsigned trial = 0; trial < 1024; ++trial) {
                for (unsigned k = 0; k < 6; ++k) {
                    unsigned x = rng() % (words*32), y;
                    if (k == 2) x = std::uniform_int_distribution<unsigned>(0,words*32-2)(rng);
                    do { y = rng() % (words*32); } while (y == x);
                    unsigned i = x/32, j = i;
                    if (k == 1) j = y/32;
                    if (k == 2) j = (x+1)/32;
                    if (k >= 3) {
                        i = std::uniform_int_distribution<unsigned>(0,words-2)(rng);
                        j = i+1;
                    }
                    Word a = data[i], b = data[j];
                    if (k <= 3) {
                        data[i] ^= 1u << (x%32);
                        if (k == 1) data[j] ^= 1u << (y%32);
                        if (k == 2) data[j] ^= 1u << ((x+1)%32);
                        if (k == 3) data[j] ^= 1u << (x%32);
                    } else if (k == 4) {
                        std::swap(data[i],data[j]);
                    } else {
                        data[i] = rng();
                        data[j] = rng();
                    }
                    if (data[i] == a && data[j] == b) continue;
                    ++attempts[k];
                    unsigned p = i%lanes, q = j%lanes;
                    Lane left = lane(data,p), right = p == q ? Lane{} : lane(data,q);
                    Lane prior = p == q ? Lane{} : base[q];
                    bool possible = left.a + right.a == base[p].a + prior.a &&
                                    left.b + right.b == base[p].b + prior.b;
                    if (possible || trial == 0) {
                        Tag changed = reference(data);
                        if (original.a == changed.a && original.b == changed.b &&
                            original.any == changed.any) {
                            assert(possible);
                            ++misses[k];
                            if (!std::memcmp(&original, &changed, sizeof(Tag))) ++guarded[k];
                            device.check(data);
                            data[i] = a;
                            data[j] = b;
                            device.check(data);
                        }
                    }
                    data[i] = a;
                    data[j] = b;
                }
            }
        }
    }
    for (unsigned k = 0; k < 6; ++k) {
        std::printf("%s: %u trials, %u legacy misses, %u new misses\n",
                    names[k], attempts[k], misses[k], guarded[k]);
        assert(guarded[k] == 0);
    }
    assert(misses[3] > 0);
}
