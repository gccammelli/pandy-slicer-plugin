/* Prints what conversions of floating-point numbers to integers give, one hash per kind and the edge cases in full.
 * test.sh builds it as the official build compiles C++ for x86-64 and as the engine is compiled for arm64: both must
 * print the same. */
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <type_traits>
#include <vector>

#define NOINLINE __attribute__((noinline))
template<class F, class T> NOINLINE T convert(F x) { return static_cast<T>(x); }
/* A loop GCC may vectorise, and an accumulation as the slicer's (a double kept in an integer). */
template<class F, class T> NOINLINE void convert_all(const F *in, T *out, size_t n) { for (size_t i = 0; i < n; ++i) out[i] = static_cast<T>(in[i]); }
template<class F, class T> NOINLINE int largest(const F *in, size_t n) { T best = 0; int at = -1; for (size_t i = 0; i < n; ++i) if (in[i] > best) { best = in[i]; at = int(i); } return at; }

template<class F> static std::vector<F> inputs() {
    std::vector<F> v{0, F(-0.0), F(0.5), F(-0.5), F(0.99), F(-0.99), F(1.5), F(-1.5), F(697e9), F(-697e9), F(1e300 * 1e10), F(-1e300 * 1e10), std::numeric_limits<F>::quiet_NaN(),
                     std::numeric_limits<F>::max(), std::numeric_limits<F>::lowest(), std::numeric_limits<F>::denorm_min()};
    for (int p : {7, 8, 15, 16, 31, 32, 62, 63, 64, 65}) for (F s : {F(1), F(-1)}) {
        F e = std::ldexp(F(1), p) * s; const F inf = std::numeric_limits<F>::infinity();
        for (F x : {e, std::nextafter(e, inf), std::nextafter(e, -inf), F(e + 1), F(e - 1), F(e + F(0.5)), F(e - F(0.5)), F(e * F(1.5))}) v.push_back(x);
    }
    uint64_t r = 0x9E3779B97F4A7C15ull;
    for (int i = 0; i < 200000; ++i) { r ^= r << 13; r ^= r >> 7; r ^= r << 17; v.push_back(std::ldexp(F(double(int64_t(r)) / 9.3e18), int(r % 71))); }
    return v;
}
/* A long double has more digits on arm64 than on x86-64: numbers that both can hold. */
template<> std::vector<long double> inputs<long double>() { std::vector<double> d = inputs<double>(); return {d.begin(), d.end()}; }
template<class F, class T> static void run(const char *name) {
    static const std::vector<F> v = inputs<F>(); uint64_t h = 1469598103934665603ull;
    auto add = [&](T t) { unsigned char b[sizeof(T)]; memcpy(b, &t, sizeof(T)); for (unsigned char c : b) { h ^= c; h *= 1099511628211ull; } };
    printf("%s:", name);
    for (size_t i = 0; i < v.size(); ++i) { T t = convert<F, T>(v[i]); add(t); if (i < 176) printf(" %lld", (long long)t); }
    /* Not for uint32: there the official build's vectorised loops give other values than its single conversions, for what
     * is below -2^31 or not below 2^32. Which loops it vectorises can't be told from here; the plugin follows the latter. */
    if (!std::is_same<T, uint32_t>::value) { std::vector<T> out(v.size()); convert_all<F, T>(v.data(), out.data(), v.size()); for (T t : out) add(t); }
    printf(" | largest %d | %016llx\n", largest<F, T>(v.data(), v.size()), (unsigned long long)h);
}
template<class F> static void all(const char *from) {
    char n[64]; auto name = [&](const char *to) { snprintf(n, sizeof n, "%s to %s", from, to); return n; };
    run<F, int8_t>(name("int8")); run<F, int16_t>(name("int16")); run<F, int32_t>(name("int32")); run<F, int64_t>(name("int64"));
    run<F, uint8_t>(name("uint8")); run<F, uint16_t>(name("uint16")); run<F, uint32_t>(name("uint32")); run<F, uint64_t>(name("uint64"));
}
/* The functions that round and convert in one step, those GCC makes one of, and what the slicer does with them. */
template<class F> static void rounding(const char *from) {
    const char *names[] = {"lrint", "llrint", "lround", "llround", "long floor", "long ceil", "long round", "long rint", "int lrint", "int lround",
                           "int floor", "int ceil", "int round", "int rint", "int nearbyint", "int trunc", "uint8 floor", "int64 of floor + 0.5"};
    constexpr int K = sizeof names / sizeof *names; uint64_t h[K] = {}; std::vector<long> shown[K];
    for (F x : inputs<F>()) {
        volatile F v = x; F y = v;
        long r[K] = {std::lrint(y), (long)std::llrint(y), std::lround(y), (long)std::llround(y), (long)std::floor(y), (long)std::ceil(y), (long)std::round(y), (long)std::rint(y),
                     (int)std::lrint(y), (int)std::lround(y), (int)std::floor(y), (int)std::ceil(y), (int)std::round(y), (int)std::rint(y), (int)std::nearbyint(y), (int)std::trunc(y),
                     (uint8_t)std::floor(y), (long)(int64_t)std::floor(y + F(0.5))};
        for (int k = 0; k < K; ++k) { h[k] = (h[k] ^ (uint64_t)r[k]) * 1099511628211ull; if (shown[k].size() < 60) shown[k].push_back(r[k]); }
    }
    for (int k = 0; k < K; ++k) { printf("%s %s:", from, names[k]); for (long l : shown[k]) printf(" %ld", l); printf(" | %016llx\n", (unsigned long long)h[k]); }
}
/* The same, stored straight into globals, fields, narrower and bit fields, and variables whose address is taken. */
struct Kept { long whole; int part; short small; uint8_t byte; int bits : 20; } kept; long global; int global_int, global_round; volatile long watched;
NOINLINE void look(long *p) { *p ^= 1; }
template<class F> NOINLINE long store(Kept &k, long *p, F x) {
    k.whole = std::lrint(x); k.part = (int)std::floor(x); k.small = (short)std::lround(x); k.byte = (uint8_t)std::ceil(x); k.bits = (int)x;
    global = std::llround(x); global_int = __builtin_irint(x); global_round = __builtin_iround(x); watched = std::llrint(x); *p = (long)x; p[1] = std::lround(x);
    long local = std::lrint(x); look(&local); local += std::lround(x); look(&local); return local;
}
template<class F> static void stored(const char *from) {
    const char *names[] = {"local", "field", "int field", "short field", "byte field", "bit field", "global", "int global", "second int global", "volatile global", "pointer", "pointer + 1"};
    constexpr int K = sizeof names / sizeof *names; long p[2]; uint64_t h[K] = {};
    for (F x : inputs<F>()) {
        long l = store<F>(kept, p, x), now[K] = {l, kept.whole, kept.part, kept.small, kept.byte, kept.bits, global, global_int, global_round, watched, p[0], p[1]};
        for (int k = 0; k < K; ++k) h[k] = (h[k] ^ (uint64_t)now[k]) * 1099511628211ull;
    }
    for (int k = 0; k < K; ++k) printf("%s stored in a %s: %016llx\n", from, names[k], (unsigned long long)h[k]);
}
int main() {
    all<double>("double"); all<float>("float"); all<long double>("long double");
    rounding<double>("double"); rounding<float>("float");
    stored<double>("double"); stored<float>("float");
}
