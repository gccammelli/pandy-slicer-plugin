#!/usr/bin/env bash
# Builds the Pandy Studio engine (Bambu Studio's CLI without its GUI) in the build container.
# Usage: engine/build-engine.sh x86_64|aarch64   Output: build/<arch>/engine/pandy-engine
# Configures upstream exactly as BuildLinux.sh does for a release (-DSLIC3R_STATIC=1 -DSLIC3R_GTK=3
# -DBBL_RELEASE_TO_PUBLIC=1 -DBBL_INTERNAL_TESTING=0, default Release build type) plus the engine overlay.
set -euo pipefail
ARCH=${1:?x86_64 or aarch64}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
JOBS=${JOBS:-10}
STUDIO_IMAGE=${STUDIO_IMAGE:-pandy-studio-build}
"$ROOT/engine/docker/check.sh" "$STUDIO_IMAGE"
EXTRA=""
[ "$ARCH" = aarch64 ] && EXTRA="-DCMAKE_TOOLCHAIN_FILE=/repo/engine/toolchains/aarch64-linux-gnu.cmake -DPKG_CONFIG_EXECUTABLE=/repo/engine/tools/pkg-config-arm64 -DOPENGL_opengl_LIBRARY=/usr/lib/x86_64-linux-gnu/libOpenGL.so -DOPENGL_glx_LIBRARY=/usr/lib/x86_64-linux-gnu/libGLX.so -DOPENGL_gl_LIBRARY=/usr/lib/x86_64-linux-gnu/libGL.so -DOPENGL_egl_LIBRARY=/usr/lib/x86_64-linux-gnu/libEGL.so -DPANDY_STATIC_EXE=ON -DPANDY_STUB_LIBDIR=/repo/build/aarch64/engine/stub-libs -DwxWidgets_CONFIG_EXECUTABLE=/repo/build/aarch64/deps/destdir/usr/local/bin/wx-config -DOPENSSL_ROOT_DIR=/opt/arm64-glib/usr -DOPENSSL_INCLUDE_DIR=/opt/arm64-glib/usr/include -DPANDY_EXTRA_INCLUDES=/opt/arm64-glib/usr/include,/opt/arm64-glib/usr/include/aarch64-linux-gnu -DOPENSSL_CRYPTO_LIBRARY=/opt/arm64-glib/usr/lib/aarch64-linux-gnu/libcrypto.a -DOPENSSL_SSL_LIBRARY=/opt/arm64-glib/usr/lib/aarch64-linux-gnu/libssl.a -DCURL_LIBRARY=/opt/arm64-glib/usr/lib/aarch64-linux-gnu/libcurl.a -DCURL_INCLUDE_DIR=/opt/arm64-glib/usr/include"
# Upstream compiles the time of the build in; CMake takes the release's own instead, so the same build gives the same file.
sudo -n docker run --rm -u "$(id -u):$(id -g)" -e SOURCE_DATE_EPOCH="$(git -C "$ROOT/third_party/bambustudio" log -1 --format=%ct)" -v "$ROOT:/repo" -w /repo "$STUDIO_IMAGE" bash -c "
  set -e
  [ $ARCH = aarch64 ] && export PKG_CONFIG=/repo/engine/tools/pkg-config-arm64
  if [ $ARCH = aarch64 ]; then bash engine/x86-conversions/build.sh; fi
  export CC=$ARCH-linux-gnu-gcc-13 CXX=$ARCH-linux-gnu-g++-13
  B=build/$ARCH/engine; rm -f \$B/pandy-engine.checked
  # Upstream's configure copies the GUI's FFmpeg libraries next to the binary; the engine never links them, so
  # empty placeholders stand in (the desktop app's video player is the only user).
  L=/repo/build/$ARCH/deps/destdir/usr/local/lib
  for f in libavcodec.so libavcodec.so.61 libavcodec.so.61.3.100 libavutil.so libavutil.so.59 libavutil.so.59.8.100 \
    libswscale.so libswscale.so.8 libswscale.so.8.1.100 libswresample.so libswresample.so.5 libswresample.so.5.1.100; do
    [ -e \$L/\$f ] || : > \$L/\$f
  done
  # arm64 has no fontconfig (system font lookup, used by the GUI's text tool): an empty archive stands in for it,
  # so its functions become traps.
  if [ $ARCH = aarch64 ]; then mkdir -p \$B/stub-libs; [ -f \$B/stub-libs/libfontconfig.a ] || aarch64-linux-gnu-ar rc \$B/stub-libs/libfontconfig.a; fi
  # arm64: glibc 2.39's hypot, cbrt and pow compiled as x86-64 compiles them (engine/x86-libm/README.md). Made anew every
  # time, in seconds. The build system doesn't know that the engine is linked with it, so another one means linking again.
  if [ $ARCH = aarch64 ]; then
    mkdir -p /repo/build/glibc && cd /repo/build/glibc
    [ -f glibc-2.39.tar.xz ] || curl -sL -o glibc-2.39.tar.xz https://ftp.gnu.org/gnu/glibc/glibc-2.39.tar.xz
    echo 'f77bd47cf8170c57365ae7bf86696c118adb3b120d3259c64c502d3dc1e2d926  glibc-2.39.tar.xz' | sha256sum -c - || { rm -f glibc-2.39.tar.xz; echo 'Run this again to download glibc anew.' >&2; exit 1; }
    rm -rf glibc-2.39 && tar xf glibc-2.39.tar.xz  # one that is there may be half unpacked
    rm -f libpandy-x86libm.a
    GLIBC_SRC=/repo/build/glibc/glibc-2.39 bash /repo/engine/x86-libm/build.sh
    cd /repo
    sha256sum build/glibc/libpandy-x86libm.a | cmp -s - \$B/x86libm.sha256 || rm -f \$B/x86libm.sha256 \$B/pandy-engine
  fi
  if [ ! -f \$B/build.ninja ]; then
    cmake -S third_party/bambustudio -B \$B -G Ninja -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
      -DCMAKE_PREFIX_PATH=/repo/build/$ARCH/deps/destdir/usr/local -DSLIC3R_STATIC=1 -DSLIC3R_GTK=3 \
      -DBBL_RELEASE_TO_PUBLIC=1 -DBBL_INTERNAL_TESTING=0 \
      -DCMAKE_PROJECT_INCLUDE=/repo/engine/overlay.cmake -DHPDF_LIBRARY=pandy-gui-only-unused -DCMAKE_EXE_LINKER_FLAGS=-Wl,--no-demangle $EXTRA
  fi
  # First link: collect the GUI symbols the CLI sources reference, turn them into traps, link again.
  for attempt in 1 2 3 4 5 6; do
    if cmake --build \$B --target pandy-engine -j $JOBS > \$B/link.log 2>&1; then break; fi
    grep -q -E 'undefined reference|multiple definition' \$B/link.log || { tail -60 \$B/link.log; exit 1; }
    python3 engine/tools/gen_traps.py \$B/link.log \$B/pandy-traps.c
    [ \$attempt = 6 ] && { tail -30 \$B/link.log; exit 1; }
  done
  # arm64: every conversion to an integer as x86-64 does it, or a reason why not (engine/x86-conversions).
  # package-android.sh only takes the very file that passed.
  if [ $ARCH = aarch64 ]; then
    sha256sum build/glibc/libpandy-x86libm.a > \$B/x86libm.sha256  # the one it is linked with
    python3 engine/x86-conversions/check.py \$B/pandy-engine.map \$B/pandy-engine
    (cd \$B && sha256sum pandy-engine > pandy-engine.checked)
  fi
  ls -l \$B/pandy-engine"
