// Independent test of the integer part of a 4-bit affine matrix-vector product.
// Each 144-byte block encodes 8 groups of 32 codes, 8 slopes, 8 offsets and
// two half factors. Keep both integer terms separate until floating scaling.
using U = unsigned;
using V = uint4;
constexpr int ROWS = 9728;
constexpr int K = 10; // 2560 inputs per matrix
static_assert(ROWS%32 == 0 && (ROWS*K)%128 == 0, "Partial tiles need a separate kernel");
constexpr unsigned MASK = 0x0f0f0f0fu;

__device__ __forceinline__ int dot(U w, U x, int a = 0) {
    int result;
    asm("dp4a.u32.s32 %0, %1, %2, %3;" : "=r"(result) : "r"(w), "r"(x), "r"(a));
    return result;
}

__device__ __forceinline__ U slopes(V h, int second) {
    return second ? ((h.w & MASK) | ((h.y >> 2) & 0x30303030)) : h.y & 0x3f3f3f3f;
}

__device__ __forceinline__ U offsets(V h, int second) {
    return second ? (((h.w >> 4) & MASK) | ((h.z >> 2) & 0x30303030)) : h.z & 0x3f3f3f3f;
}

__device__ __forceinline__ int byte(U w, int g) {
    return (w >> (8*(g & 3))) & 255;
}

// Keep the original representation with a permutation of 16-byte units.
// A warp consumes 32 independent blocks from the same input vector.
extern "C" __global__ void stripe(const V *in, V *out) {
    const int b = blockIdx.x * blockDim.x + threadIdx.x;
    const int row = b / K;
    const int t = ((row / 32)*K + b%K)*32;
    #pragma unroll
    for (int j=0; j<9; ++j) out[9*t + 32*j + row%32] = in[9*b+j];
}

// Independent reverse pass for a byte-for-byte check, including scale bits.
extern "C" __global__ void unstripe(const V *in, V *out) {
    const int i = blockIdx.x * blockDim.x + threadIdx.x;
    const int group = i/32;
    const int b = ((group/K)*32+i%32)*K + group%K;
    #pragma unroll
    for (int j=0; j<9; ++j) out[b*9+j] = in[288*group+32*j+i%32];
}

// One block of 8 threads per input block. Signed low and high digits fit
// in bytes even for 32 copies of -128. Also prepare ordinary 32-bit sums.
struct Sums {
    int plain[8];
    U lo[2], hi[2];
};

template<bool digits>
__device__ __forceinline__ void reduce(const U *x, Sums *s) {
    const int b = blockIdx.x, g = threadIdx.x;
    int a = 0, c = 0;
    #pragma unroll
    for (int j=0; j<8; j+=2) {
        a = dot(0x01010101, x[64*b+8*g+j], a);
        c = dot(0x01010101, x[64*b+8*g+j+1], c);
    }
    const int sum = a + c;
    s[b].plain[g] = sum;
    if (!digits) return;
    U lo = (U(sum) & 255u) << ((g%4)*8);
    U hi = (U(((sum+128+4096) >> 8)-16) & 255u) << ((g%4)*8);
    #pragma unroll
    for (int step=2; step; step/=2) {
        lo |= __shfl_xor_sync(255, lo, step);
        hi |= __shfl_xor_sync(255, hi, step);
    }
    if (g%4 == 0) {
        s[b].lo[g/4] = lo;
        s[b].hi[g/4] = hi;
    }
}

extern "C" __global__ void prepare(const U *x, Sums *s) { reduce<true>(x,s); }
extern "C" __global__ void plain(const U *x, Sums *s) { reduce<false>(x,s); }

// Controls with packed weights in the original order. Each block of 256
// codes is shared among L lanes. Precomputed sums are available in all cases.
template<int L, int inputs>
__device__ __forceinline__ void direct(const V *__restrict__ weights,
                                       const U *__restrict__ x,
                                       const Sums *__restrict__ s, int2 *__restrict__ out) {
    const int tid = blockIdx.x*blockDim.x + threadIdx.x, b = tid/L, lane = tid%L;
    const int k = b/(K*ROWS)*K + b%K;
    const int blocks = gridDim.x * blockDim.x/L;
    #pragma unroll
    for (int vno=0; vno<inputs; ++vno) {
        const int slot = k + vno*(blocks/ROWS);
        V h = weights[9*b];
        const U *q = (const U *)(weights+9*b+1);
        int a = 0, c = 0;
        #pragma unroll
        for (int g=0; g<8; g+=2) {
            int lo = 0, hi = 0;
            #pragma unroll
            for (int j=0; j<8; j+=L) {
                U w = q[g*4+j+lane];
                lo = dot(w & MASK, x[slot*64+8*g+j+lane], lo);
                hi = dot((w >> 4) & MASK, x[slot*64+8*g+j+lane+8], hi);
            }
            U m = slopes(h, g/4);
            a += lo*byte(m,g) + hi*byte(m,g+1);
        }
        #pragma unroll
        for (int g=0; g<8; g+=L) {
            int idx = g + lane;
            c += byte(offsets(h, idx/4), idx) * s[slot].plain[idx];
        }
        #pragma unroll
        for (int n=L/2; n; n>>=1) {
            a += __shfl_xor_sync(~0u, a, n);
            c += __shfl_xor_sync(~0u, c, n);
        }
        if (!lane) out[b+vno*blocks] = make_int2(a, c);
    }
}

__device__ __forceinline__ int four(V w, V v, int shift) {
    int a = dot((w.x >> shift)&MASK, v.x);
    int b = dot((w.y >> shift)&MASK, v.y);
    return dot((w.z >> shift)&MASK, v.z, a) + dot((w.w >> shift)&MASK, v.w, b);
}

template<bool permute, bool digits, int inputs>
__device__ __forceinline__ void one(const V *__restrict__ weights,
                                       const V *__restrict__ x,
                                       const Sums *__restrict__ s, int2 *__restrict__ out) {
    const int i = blockIdx.x*blockDim.x + threadIdx.x;
    const int b = permute ? ((i/32)/K*32+i%32)*K+(i/32)%K : i;
    const int k = b/(K*ROWS)*K + b%K;
    const int blocks = gridDim.x * blockDim.x;
    #pragma unroll
    for (int vno=0; vno<inputs; ++vno) {
        const int slot = k + vno*(blocks/ROWS);
        const int stride = permute ? 32 : 1;
        const V *w = weights + (permute ? (i/32)*288+i%32 : 9*i);
        const V h = w[0];
        int a = 0, c = 0;
        #pragma unroll
        for (int g=0; g<8; g+=2) {
            const V u = w[(g+1)*stride], v = w[(g+2)*stride];
            const V *p = x + 16*slot + 2*g;
            int lo = four(u,p[0],0) + four(v,p[1],0);
            int hi = four(u,p[2],4) + four(v,p[3],4);
            U m = slopes(h, g/4);
            a += lo*byte(m,g) + hi*byte(m,g+1);
        }
        if (digits) {
            int lower = dot(offsets(h,0),s[slot].lo[0]);
            int upper = dot(offsets(h,0),s[slot].hi[0]);
            c = dot(offsets(h,1),s[slot].lo[1],lower) + 256*dot(offsets(h,1),s[slot].hi[1],upper);
        } else {
            #pragma unroll
            for (int g=0; g<8; ++g) c += byte(offsets(h,g/4),g) * s[slot].plain[g];
        }
        out[b+vno*blocks] = make_int2(a,c);
    }
}

#define CONTROL(name, L, N) \
extern "C" __global__ void name(const V *w, const U *x, const Sums *s, int2 *o) { \
    direct<L, N>(w, x, s, o); \
}
#define SINGLE(name, P, D, N) \
extern "C" __global__ void name(const V *w, const V *x, const Sums *s, int2 *o) { \
    one<P, D, N>(w, x, s, o); \
}
#define VARIANTS(N) \
    CONTROL(lanes8_##N, 8, N) \
    CONTROL(lanes4_##N, 4, N) \
    CONTROL(lanes2_##N, 2, N) \
    SINGLE(striped_##N, true, false, N) \
    SINGLE(digits_##N, true, true, N)
VARIANTS(1)
VARIANTS(2)
VARIANTS(4)
VARIANTS(8)
SINGLE(lanes1_1, false, false, 1)
SINGLE(direct_digits_1, false, true, 1)
