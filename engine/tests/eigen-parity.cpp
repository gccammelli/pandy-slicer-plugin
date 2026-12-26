/* Hashes Eigen results on fixed pseudo-random inputs, one line per group. Built for x86-64 and arm64 with the engine's
 * compilers and flags (eigen-parity.sh), both must print the same lines: every operation bit for bit identical.
 * Known to differ and left out, because nothing the slicer runs uses them (checked in libslic3r and libnest2d of
 * 02.09.02.65; look again on an update): partialPivLu of more than 4 rows, and sqrt, sin, cos, exp and log of whole
 * arrays. Float sqrt of an array can't match: on x86-64 it is an approximation that depends on the CPU's make. */
#include <Eigen/Dense>
#include <Eigen/Geometry>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <map>
#include <string>
using namespace Eigen;

static uint64_t rng = 0x9E3779B97F4A7C15ull;
static double next() { rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17; return (rng >> 11) / 9007199254740992.0 * 200.0 - 100.0; }
static std::map<std::string, uint64_t> hashes;
template<class T> static void add(const std::string &name, T v) {
    uint64_t &h = hashes.emplace(name, 1469598103934665603ull).first->second;
    unsigned char b[sizeof(T)]; memcpy(b, &v, sizeof(T));
    for (unsigned char c : b) { h ^= c; h *= 1099511628211ull; }
}
template<class M> static M rnd(Index r = M::RowsAtCompileTime, Index c = M::ColsAtCompileTime) {
    M m(r, c); for (Index i = 0; i < m.size(); ++i) m.data()[i] = (typename M::Scalar)next(); return m;
}
template<class M> static void all(const std::string &name, const M &m) { for (Index i = 0; i < m.size(); ++i) add(name, m.data()[i]); }

template<class S, int N> static void vectors(const std::string &t) {
    using V = Matrix<S, N, 1>; using Q = Matrix<S, N, N>;
    V a = rnd<V>(), b = rnd<V>(); Q m = rnd<Q>(), n = rnd<Q>(); std::string s = t + std::to_string(N) + " ";
    add<S>(s + "sum", a.sum()); add<S>(s + "dot", a.dot(b)); add<S>(s + "norm", a.norm()); add<S>(s + "sqnorm", (a - b).squaredNorm());
    add<S>(s + "prod", a.prod()); add<S>(s + "minmax", a.minCoeff()); add<S>(s + "minmax", a.cwiseAbs().maxCoeff());
    all(s + "normalized", V(a.normalized())); all(s + "mat*vec", V(m * a)); all(s + "mat*mat", Q(m * n)); all(s + "mat^T*vec", V(m.transpose() * a));
    all(s + "inverse", Q(m.inverse())); add<S>(s + "det", m.determinant());
}
template<class S> static void geometry(const std::string &t) {
    using V = Matrix<S, 3, 1>; V a = rnd<V>(), b = rnd<V>();
    all(t + "cross", V(a.cross(b)));
    Quaternion<S> p(AngleAxis<S>((S)(next() / 40), a.normalized())), q = Quaternion<S>::FromTwoVectors(a, b);
    all(t + "quat*quat", Matrix<S, 4, 1>((p * q).coeffs())); all(t + "quat*vec", V(q * a)); all(t + "quat matrix", Matrix<S, 3, 3>((p * q).toRotationMatrix()));
    all(t + "quat conj", Matrix<S, 4, 1>(p.conjugate().coeffs())); all(t + "slerp", Matrix<S, 4, 1>(p.slerp((S)0.3, q).coeffs()));
    Matrix<S, 4, 1> c = rnd<Matrix<S, 4, 1>>(), d = rnd<Matrix<S, 4, 1>>(); all(t + "cross3", Matrix<S, 4, 1>(c.cross3(d)));
    Transform<S, 3, Affine, DontAlign> x = Transform<S, 3, Affine, DontAlign>::Identity(), y; x.linear() = rnd<Matrix<S, 3, 3>>(); x.translation() = a; y = x; y.rotate(q); y.translate(b);
    all(t + "affine*point", V(y * b)); all(t + "affine*affine", Matrix<S, 4, 4>((x * y).matrix())); all(t + "affine inverse", Matrix<S, 4, 4>(y.inverse().matrix()));
}
template<class S> static void dynamic(const std::string &t, int n) {
    using V = Matrix<S, Dynamic, 1>; using M = Matrix<S, Dynamic, Dynamic>;
    V a = rnd<V>(n, 1), b = rnd<V>(n, 1); M m = rnd<M>(n, 3), sq = rnd<M>(n, n), o = rnd<M>(n, n);
    add<S>(t + "sum", a.sum()); add<S>(t + "dot", a.dot(b)); add<S>(t + "norm", a.norm()); all(t + "gemv", V(sq * a)); all(t + "gemv T", V(sq.transpose() * a));
    all(t + "gemm", M(sq * o)); all(t + "gram", M(m.transpose() * m)); all(t + "row sums", V(m.rowwise().sum())); all(t + "col norms", M(m.colwise().norm()));
    M spd = sq * sq.transpose() + M::Identity(n, n); all(t + "ldlt", V(spd.ldlt().solve(a))); all(t + "llt", V(spd.llt().solve(a)));
    all(t + "lu", V(sq.fullPivLu().solve(a)));
    if (n >= 3) { all(t + "qr", V(m.colPivHouseholderQr().solve(a))); all(t + "householder qr", V(m.householderQr().solve(a)));
        SelfAdjointEigenSolver<M> e(M(m.transpose() * m)); all(t + "eigen", M(e.eigenvectors())); JacobiSVD<M> v(m, ComputeThinU | ComputeThinV); all(t + "svd", M(v.matrixV())); }
    all(t + "quotient", V(a.cwiseQuotient(b)));
}

/* min and max where the order matters: 0 and -0, NaN, infinity. The bits say which of two equal ones came out. */
template<class S, int N> static void special(const std::string &t) {
    const S values[] = {S(0), -S(0), S(1), S(-1), std::numeric_limits<S>::quiet_NaN(), std::numeric_limits<S>::infinity(), -std::numeric_limits<S>::infinity()};
    using V = Matrix<S, N, 1>; V a, b; std::string s = t + std::to_string(N) + " special ";
    auto bits = [&](const std::string &name, S v) { add<S>(name, v == v ? v : S(12345)); };  // any NaN is a NaN
    for (int i = 0; i < N; ++i) { a[i] = values[int(next() + 100) % 7]; b[i] = values[int(next() + 100) % 7]; }
    V lo = a.cwiseMin(b), hi = a.cwiseMax(b);
    for (int i = 0; i < N; ++i) { bits(s + "cwiseMin", lo[i]); bits(s + "cwiseMax", hi[i]); }
    bits(s + "minCoeff", a.minCoeff()); bits(s + "maxCoeff", a.maxCoeff());
}

int main() {
    for (int i = 0; i < 20000; ++i) {
        vectors<float, 2>("float"); vectors<float, 3>("float"); vectors<float, 4>("float");
        vectors<double, 2>("double"); vectors<double, 3>("double"); vectors<double, 4>("double");
        geometry<float>("float "); geometry<double>("double ");
        special<float, 3>("float"); special<float, 4>("float"); special<float, 8>("float"); special<double, 2>("double"); special<double, 3>("double"); special<double, 4>("double");
        if (i % 20 == 0) for (int n : {3, 5, 8, 17}) { dynamic<float>("floatX ", n); dynamic<double>("doubleX ", n); }
    }
    for (const auto &[name, h] : hashes) printf("%016llx %s\n", (unsigned long long)h, name.c_str());
}
