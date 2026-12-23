/* Included ahead of every C++ source of the arm64 engine (engine/overlay.cmake), so that Eigen 3.3.7, which upstream
 * bundles, computes in the order its x86-64 code does. Without it, floating-point sums round differently in the last
 * digit, and the phone's G-code differs from the official build's in a few lines. Three parts, none of which changes
 * upstream's source:
 *
 * 1. The sum of a four-float packet: Eigen's NEON code adds (a0+a1)+(a2+a3), its SSE code (a0+a2)+(a1+a3).
 * 2. The smaller or larger of 0 and -0, or of a number and a NaN: SSE gives the second, NEON -0 or 0, or the NaN.
 * 3. Quaternion products, cross3 and 4x4 inverses: Eigen has SSE versions of these and none for NEON, where its plain
 *    code multiplies and adds in another order. The SSE versions themselves are compiled here, on NEON's instructions.
 *
 * engine/tests/eigen-parity.sh compares both processors. Left out because the slicer's code doesn't use them: vectorised
 * float sqrt (on x86-64 an approximation that depends on the CPU's make), sin, cos, exp and log of whole arrays, and
 * partialPivLu of more than 4 rows. */
#if defined(__cplusplus) && defined(__aarch64__) && __has_include(<Eigen/Geometry>)
#ifndef PANDY_EIGEN_X86_ORDER_H
#define PANDY_EIGEN_X86_ORDER_H
#include <arm_neon.h>

/* Eigen's predux<Packet4f> calls vpadd_f32(a_lo, a_hi), then vpadd_f32(sum, sum). The first becomes a lane by lane sum
 * of the halves, the second stays. Named by argument: any other use of vpadd_f32 fails to compile instead of changing. */
static inline float32x2_t pandy_vpadd_a_lo(float32x2_t low, float32x2_t high) { return vadd_f32(low, high); }
static inline float32x2_t pandy_vpadd_sum(float32x2_t a, float32x2_t b) { return vpadd_f32(a, b); }
/* minps and maxps: a if it is smaller (larger), else b. */
static inline float32x4_t pandy_vminq_f32(float32x4_t a, float32x4_t b) { return vbslq_f32(vcltq_f32(a, b), a, b); }
static inline float32x4_t pandy_vmaxq_f32(float32x4_t a, float32x4_t b) { return vbslq_f32(vcgtq_f32(a, b), a, b); }
static inline float64x2_t pandy_vminq_f64(float64x2_t a, float64x2_t b) { return vbslq_f64(vcltq_f64(a, b), a, b); }
static inline float64x2_t pandy_vmaxq_f64(float64x2_t a, float64x2_t b) { return vbslq_f64(vcgtq_f64(a, b), a, b); }
/* The same over the lanes of one packet, in the order of SSE's predux_min and predux_max; named by argument as above. */
static inline float32x2_t pandy_vpmin_a_lo(float32x2_t low, float32x2_t high) { return vbsl_f32(vclt_f32(low, high), low, high); }
static inline float32x2_t pandy_vpmax_a_lo(float32x2_t low, float32x2_t high) { return vbsl_f32(vcgt_f32(low, high), low, high); }
static inline float32x2_t pandy_vpmin_min(float32x2_t a, float32x2_t) { return vdup_n_f32(a[0] < a[1] ? a[0] : a[1]); }
static inline float32x2_t pandy_vpmax_max(float32x2_t a, float32x2_t) { return vdup_n_f32(a[0] > a[1] ? a[0] : a[1]); }
static inline float64x2_t pandy_vpminq_a(float64x2_t a, float64x2_t) { return vdupq_n_f64(a[0] < a[1] ? a[0] : a[1]); }
static inline float64x2_t pandy_vpmaxq_a(float64x2_t a, float64x2_t) { return vdupq_n_f64(a[0] > a[1] ? a[0] : a[1]); }
#define vpadd_f32(a, b) pandy_vpadd_##a(a, b)
#define vminq_f32 pandy_vminq_f32
#define vmaxq_f32 pandy_vmaxq_f32
#define vminq_f64 pandy_vminq_f64
#define vmaxq_f64 pandy_vmaxq_f64
#define vpmin_f32(a, b) pandy_vpmin_##a(a, b)
#define vpmax_f32(a, b) pandy_vpmax_##a(a, b)
#define vpminq_f64(a, b) pandy_vpminq_##a(a, b)
#define vpmaxq_f64(a, b) pandy_vpmaxq_##a(a, b)
#include <Eigen/Core>
#undef vpadd_f32
#undef vminq_f32
#undef vmaxq_f32
#undef vminq_f64
#undef vmaxq_f64
#undef vpmin_f32
#undef vpmax_f32
#undef vpminq_f64
#undef vpmaxq_f64

#include <Eigen/Geometry>
#include <Eigen/LU>
#if EIGEN_WORLD_VERSION != 3 || EIGEN_MAJOR_VERSION != 3 || EIGEN_MINOR_VERSION != 7 || !defined(EIGEN_VECTORIZE_NEON)
#error "Another Eigen than 3.3.7 on NEON: compare its NEON and SSE code again (engine/tests/eigen-parity.sh)"
#endif

/* The SSE instructions Eigen's two files use, lane for lane as Intel defines them. */
namespace pandy_sse {
typedef float32x4_t __m128;
typedef float64x2_t __m128d;
typedef int32x4_t __m128i;
static inline __m128 _mm_setr_ps(float a, float b, float c, float d) { return __m128{a, b, c, d}; }
static inline __m128d _mm_setr_pd(double a, double b) { return __m128d{a, b}; }
static inline __m128i _mm_set_epi32(int d, int c, int b, int a) { return __m128i{a, b, c, d}; }
static inline __m128 _mm_set_ss(float a) { return __m128{a, 0, 0, 0}; }
static inline __m128d _mm_set_sd(double a) { return __m128d{a, 0}; }
static inline __m128 _mm_setzero_ps() { return vdupq_n_f32(0); }
static inline __m128d _mm_setzero_pd() { return vdupq_n_f64(0); }
static inline __m128 _mm_load_ps(const float *p) { return vld1q_f32(p); }
static inline __m128 _mm_castsi128_ps(__m128i a) { return vreinterpretq_f32_s32(a); }
static inline __m128d _mm_castsi128_pd(__m128i a) { return vreinterpretq_f64_s32(a); }
static inline __m128 _mm_add_ps(__m128 a, __m128 b) { return vaddq_f32(a, b); }
static inline __m128 _mm_sub_ps(__m128 a, __m128 b) { return vsubq_f32(a, b); }
static inline __m128 _mm_mul_ps(__m128 a, __m128 b) { return vmulq_f32(a, b); }
static inline __m128d _mm_add_pd(__m128d a, __m128d b) { return vaddq_f64(a, b); }
static inline __m128d _mm_sub_pd(__m128d a, __m128d b) { return vsubq_f64(a, b); }
static inline __m128d _mm_mul_pd(__m128d a, __m128d b) { return vmulq_f64(a, b); }
/* ..._ss and ..._sd: the first lane only, the others from a. */
static inline __m128 _mm_add_ss(__m128 a, __m128 b) { a[0] = a[0] + b[0]; return a; }
static inline __m128 _mm_sub_ss(__m128 a, __m128 b) { a[0] = a[0] - b[0]; return a; }
static inline __m128 _mm_mul_ss(__m128 a, __m128 b) { a[0] = a[0] * b[0]; return a; }
static inline __m128 _mm_div_ss(__m128 a, __m128 b) { a[0] = a[0] / b[0]; return a; }
static inline __m128d _mm_add_sd(__m128d a, __m128d b) { a[0] = a[0] + b[0]; return a; }
static inline __m128d _mm_sub_sd(__m128d a, __m128d b) { a[0] = a[0] - b[0]; return a; }
static inline __m128d _mm_mul_sd(__m128d a, __m128d b) { a[0] = a[0] * b[0]; return a; }
static inline __m128d _mm_div_sd(__m128d a, __m128d b) { a[0] = a[0] / b[0]; return a; }
static inline __m128 _mm_cmpneq_ss(__m128 a, __m128 b) { uint32x4_t r = vreinterpretq_u32_f32(a); r[0] = a[0] != b[0] ? ~0u : 0u; return vreinterpretq_f32_u32(r); }
static inline __m128d _mm_cmpneq_sd(__m128d a, __m128d b) { uint64x2_t r = vreinterpretq_u64_f64(a); r[0] = a[0] != b[0] ? ~0ull : 0ull; return vreinterpretq_f64_u64(r); }
static inline __m128 _mm_and_ps(__m128 a, __m128 b) { return vreinterpretq_f32_u32(vandq_u32(vreinterpretq_u32_f32(a), vreinterpretq_u32_f32(b))); }
static inline __m128d _mm_and_pd(__m128d a, __m128d b) { return vreinterpretq_f64_u64(vandq_u64(vreinterpretq_u64_f64(a), vreinterpretq_u64_f64(b))); }
static inline __m128 _mm_xor_ps(__m128 a, __m128 b) { return vreinterpretq_f32_u32(veorq_u32(vreinterpretq_u32_f32(a), vreinterpretq_u32_f32(b))); }
static inline __m128d _mm_xor_pd(__m128d a, __m128d b) { return vreinterpretq_f64_u64(veorq_u64(vreinterpretq_u64_f64(a), vreinterpretq_u64_f64(b))); }
static inline __m128 _mm_movehl_ps(__m128 a, __m128 b) { return __m128{b[2], b[3], a[2], a[3]}; }
static inline __m128 _mm_movelh_ps(__m128 a, __m128 b) { return __m128{a[0], a[1], b[0], b[1]}; }
static inline __m128 _mm_unpackhi_ps(__m128 a, __m128 b) { return vzip2q_f32(a, b); }
static inline __m128 _mm_unpacklo_ps(__m128 a, __m128 b) { return vzip1q_f32(a, b); }
static inline __m128d _mm_unpackhi_pd(__m128d a, __m128d b) { return vzip2q_f64(a, b); }
static inline __m128d _mm_unpacklo_pd(__m128d a, __m128d b) { return vzip1q_f64(a, b); }
static inline __m128 _mm_shuffle_ps(__m128 a, __m128 b, int i) { return __m128{a[i & 3], a[(i >> 2) & 3], b[(i >> 4) & 3], b[(i >> 6) & 3]}; }
static inline __m128d _mm_shuffle_pd(__m128d a, __m128d b, int i) { return __m128d{a[i & 1], b[(i >> 1) & 1]}; }
}
/* The files open namespace Eigen::internal themselves; "SSE" in them is only the name of the architecture they are for. */
namespace Eigen { namespace internal { using namespace pandy_sse; } }
#define vec4f_swizzle1(v, p, q, r, s) _mm_shuffle_ps((v), (v), ((s) << 6 | (r) << 4 | (q) << 2 | (p)))
#define SSE NEON
#include <Eigen/src/Geometry/arch/Geometry_SSE.h>
#include <Eigen/src/LU/arch/Inverse_SSE.h>
#undef SSE
#undef vec4f_swizzle1

/* Says in the object file that this header was there: x86-conversions/check.py fails without it. */
__asm__(".pushsection .note.pandy.eigen,\"e\",%progbits\n\t.string \"x86 order\"\n\t.popsection");
#endif
#endif
