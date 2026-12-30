#!/usr/bin/env bash
# Whether Eigen gives the same bits on x86-64 and arm64, built as the engine builds it (engine/eigen-x86-order.h).
# Usage: engine/tests/eigen-parity.sh   needs the pandy-studio-build image and an arm64 emulator (PANDY_QEMU)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd); QEMU=${PANDY_QEMU:-/usr/bin/qemu-aarch64-static}
[ -f "$ROOT/build/glibc/libpandy-x86libm.a" ] || { echo "Run engine/build-engine.sh aarch64 first (it builds the maths library)"; exit 1; }
[ -x "$QEMU" ] || { echo "No emulator at $QEMU: set PANDY_QEMU"; exit 1; }
STUDIO_IMAGE=${STUDIO_IMAGE:-pandy-studio-build}
"$ROOT/engine/docker/check.sh" "$STUDIO_IMAGE"
mkdir -p "$ROOT/build/eigen-parity"
sudo -n docker run --rm -u "$(id -u):$(id -g)" -v "$ROOT:/repo" -v "$QEMU:/usr/bin/qemu-aarch64-static:ro" -w /repo "$STUDIO_IMAGE" bash -ec '
  I=third_party/bambustudio/src/eigen; O=build/eigen-parity; F="-O3 -DNDEBUG -std=gnu++17 -fsigned-char -I$I"
  x86_64-linux-gnu-g++-13 $F engine/tests/eigen-parity.cpp -o $O/x86_64
  bash engine/x86-conversions/build.sh
  aarch64-linux-gnu-g++-13 $F -ffp-contract=off -U__ARM_FEATURE_FMA -fplugin=build/x86-conversions/plugin.so -static -include engine/eigen-x86-order.h engine/tests/eigen-parity.cpp -Wl,--whole-archive build/glibc/libpandy-x86libm.a -Wl,--no-whole-archive -o $O/aarch64
  $O/x86_64 > $O/x86_64.txt; qemu-aarch64-static $O/aarch64 > $O/aarch64.txt'
cd "$ROOT/build/eigen-parity"
[ -s x86_64.txt ] || { echo "The test printed nothing"; exit 1; }
diff x86_64.txt aarch64.txt || { echo "Eigen differs between x86-64 and arm64"; exit 1; }
echo "$(wc -l < x86_64.txt) groups of Eigen operations are bit-identical"
