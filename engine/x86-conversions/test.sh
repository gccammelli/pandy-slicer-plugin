#!/usr/bin/env bash
# Whether the plugin gives what the official x86-64 build gives: test.cpp, built both ways, must print the same.
# Usage: engine/x86-conversions/test.sh   needs the pandy-studio-build image and an arm64 emulator (PANDY_QEMU)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd); QEMU=${PANDY_QEMU:-/usr/bin/qemu-aarch64-static}
[ -x "$QEMU" ] || { echo "No emulator at $QEMU: set PANDY_QEMU"; exit 1; }
STUDIO_IMAGE=${STUDIO_IMAGE:-pandy-studio-build}
"$ROOT/engine/docker/check.sh" "$STUDIO_IMAGE"
sudo -n docker run --rm -u "$(id -u):$(id -g)" -v "$ROOT:/repo" -v "$QEMU:/usr/bin/qemu-aarch64-static:ro" -w /repo "$STUDIO_IMAGE" bash -euo pipefail -c '
  bash engine/x86-conversions/build.sh; O=build/x86-conversions; F="-DNDEBUG -std=gnu++17 -fsigned-char engine/x86-conversions/test.cpp"
  for opt in -O3 -O2 -O0 -O2,-fno-math-errno; do
    x86_64-linux-gnu-g++-13 ${opt/,/ } $F -o $O/x86_64
    aarch64-linux-gnu-g++-13 ${opt/,/ } $F -ffp-contract=off -static -fchecking=2 -fplugin=$O/plugin.so -o $O/aarch64
    aarch64-linux-gnu-g++-13 ${opt/,/ } $F -ffp-contract=off -static -o $O/without
    $O/x86_64 > $O/x86_64$opt.txt; qemu-aarch64-static $O/aarch64 > $O/aarch64$opt.txt; qemu-aarch64-static $O/without > $O/without$opt.txt
  done'
cd "$ROOT/build/x86-conversions"; bad=0
for opt in -O3 -O2 -O0 -O2,-fno-math-errno; do
  [ -s x86_64$opt.txt ] || { echo "The test printed nothing"; exit 1; }
  ! cmp -s x86_64$opt.txt without$opt.txt || { echo "$opt: the same without the plugin, so this tests nothing"; exit 1; }
  diff x86_64$opt.txt aarch64$opt.txt > diff$opt.txt || { bad=1; echo "$opt: differs from x86-64:"; grep '^[<>]' diff$opt.txt | cut -c1-200; }
done
[ $bad = 0 ] && echo "$(wc -l < x86_64-O3.txt) kinds of conversion give x86-64's values at -O0, -O2 and -O3, and with -fno-math-errno"
