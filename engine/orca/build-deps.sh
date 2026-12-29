#!/usr/bin/env bash
# Orca's pinned dependency recipes; separate prefix from the Bambu engine.
set -euo pipefail
ARCH=${1:?x86_64 or aarch64}
case "$ARCH" in x86_64|aarch64) ;; *) echo 'Unsupported architecture' >&2; exit 2 ;; esac
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
python3 "$ROOT/engine/orca/checkout.py"
ORCA_IMAGE=${ORCA_IMAGE:-pandy-orca-build}
"$ROOT/engine/orca/docker/check.sh" "$ORCA_IMAGE"
python3 "$ROOT/engine/orca/made_from.py" start deps "$ARCH"
# OpenCV compiles its build time in; CMake takes this instead, so the same build gives the same engine.
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git -C "$ROOT/third_party/orcaslicer" log -1 --format=%ct)}
sudo -n docker run --rm -u "$(id -u):$(id -g)" \
  -e SOURCE_DATE_EPOCH="$SOURCE_DATE_EPOCH" \
  -e CMAKE_BUILD_PARALLEL_LEVEL="${JOBS:-2}" -e ARCH="$ARCH" -e GIT_CEILING_DIRECTORIES=/repo/build \
  -v "$ROOT:/repo" -w /repo "$ORCA_IMAGE" bash -euc '
    export PATH=/repo/engine/orca:$PATH
    export CC=clang-18 CXX=clang++-18
    extra=()
    if [[ $ARCH == aarch64 ]]; then
      export CC=/repo/engine/orca/cc-aarch64 CXX=/repo/engine/orca/cxx-aarch64
      export PKG_CONFIG=/repo/engine/tools/pkg-config-arm64
      extra+=(-DCMAKE_TOOLCHAIN_FILE=/repo/engine/orca/toolchain-aarch64.cmake
        -DPKG_CONFIG_EXECUTABLE=/repo/engine/tools/pkg-config-arm64)
    fi
    B=/repo/build/orca/$ARCH/deps
    # Configure from the build folder. Upstream asks git, from the current folder, whether this is a repository and
    # writes its patch commands to match; the patches themselves are applied below GIT_CEILING_DIRECTORIES, where
    # there is none. From /repo a normal clone answers yes (a ceiling never hides the current folder) and a worktree no.
    mkdir -p "$B" && cd "$B"
    cmake -S /repo/third_party/orcaslicer/deps -B "$B" -G Ninja \
      -DDESTDIR=$B/destdir -DDEP_DOWNLOAD_DIR=/repo/build/orca/downloads \
      -DSLIC3R_CAD=OFF "${extra[@]}"
    targets=$(ninja -C "$B" -t targets all | cut -d: -f1 | grep -E "^dep_(Boost|TBB|Cereal|Draco|NLopt|libnoise|OpenVDB|OpenCV|Eigen|CGAL|Qhull|OCCT|Assimp|GMP|MPFR|PNG|ZLIB|FREETYPE|OpenSSL|CURL|JPEG|EXPAT|wxWidgets)$")
    if [[ $ARCH == aarch64 ]]; then
      targets=$(printf "%s\n" "$targets" | grep -Ev "^dep_(OpenSSL|CURL)$")
    fi
    cmake --build "$B" -j 1 --target $targets
    # What the engine needs changed in them, before they are recorded as done: nothing may write here after that.
    # Its configure step copies the FFmpeg libraries of the GUI next to the binary; the engine never links them, so
    # empty placeholders stand in (the video player of the desktop app is the only user).
    for f in libavformat.so libavformat.so.61 libavformat.so.61.1.100 libavcodec.so libavcodec.so.61 libavcodec.so.61.3.100 libavutil.so libavutil.so.59 libavutil.so.59.8.100 \
      libswscale.so libswscale.so.8 libswscale.so.8.1.100 libswresample.so libswresample.so.5 libswresample.so.5.1.100; do
      [ -e "$B/destdir/usr/local/lib/$f" ] || : > "$B/destdir/usr/local/lib/$f"
    done
    # arm64: Eigen 5 gives NEON a two-float half packet, which x86-64 has not. With it a three-float vector is
    # summed (a0+a1)+a2 instead of a0+(a1+a2). Name the full packet as its own half, as SSE does (README.md).
    if [[ $ARCH == aarch64 ]]; then
      H=$B/destdir/usr/local/include/eigen3/Eigen/src/Core/arch/NEON/PacketMath.h
      changed() { grep -c "typedef Packet4f half;\|using half = Packet4f;" "$H" || true; }
      [ "$(changed)" = 2 ] || sed -i "s/typedef Packet2f half;/typedef Packet4f half;/; s/using half = Packet2f;/using half = Packet4f;/" "$H"
      [ "$(changed)" = 2 ] || { echo "Eigen NEON half-packet change did not apply" >&2; exit 1; }
    fi
  '
"$ROOT/engine/tools/check-nlopt.sh" "$ROOT/build/orca/$ARCH/deps"
if [ "$ARCH" = x86_64 ]; then "$ROOT/engine/tools/check-wxwidgets.sh" "$ROOT/build/orca/$ARCH/deps"; fi
python3 "$ROOT/engine/orca/made_from.py" done deps "$ARCH"
