#!/usr/bin/env bash
# Builds the engine's third-party libraries with Bambu Studio's own pinned dependency recipes (deps/), in the build
# container. Usage: engine/build-deps.sh x86_64|aarch64. Output: build/<arch>/deps/destdir/usr/local
set -euo pipefail
ARCH=${1:?x86_64 or aarch64}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
JOBS=${JOBS:-10}
STUDIO_IMAGE=${STUDIO_IMAGE:-pandy-studio-build}
"$ROOT/engine/docker/check.sh" "$STUDIO_IMAGE"
# What the command-line slicer links. wxWidgets is built as the official build has it (static, GTK3): the CLI's
# sources run some of its code at startup. No GLFW, GLEW, OpenCSG, FFmpeg or libharu (GUI only).
TARGETS="dep_Boost dep_TBB dep_Cereal dep_NLopt dep_libnoise dep_OpenVDB dep_OpenCV dep_CGAL dep_Qhull dep_OCCT dep_Assimp dep_GMP dep_MPFR dep_PNG dep_ZLIB dep_EXPAT dep_FREETYPE dep_OpenSSL dep_CURL dep_wxWidgets dep_OpenMeshCraft"
# OpenGL is only looked up by GUI recipes the arm64 build never links; the x86-64 entries satisfy the lookup.
TOOLCHAIN=""
[ "$ARCH" = aarch64 ] && TARGETS=${TARGETS/dep_OpenSSL dep_CURL /} && TOOLCHAIN="-DCMAKE_TOOLCHAIN_FILE=/repo/engine/toolchains/aarch64-linux-gnu.cmake -DPKG_CONFIG_EXECUTABLE=/repo/engine/tools/pkg-config-arm64 -DOPENGL_opengl_LIBRARY=/usr/lib/x86_64-linux-gnu/libOpenGL.so -DOPENGL_glx_LIBRARY=/usr/lib/x86_64-linux-gnu/libGLX.so -DOPENGL_gl_LIBRARY=/usr/lib/x86_64-linux-gnu/libGL.so -DOPENGL_egl_LIBRARY=/usr/lib/x86_64-linux-gnu/libEGL.so"
# The recipes patch sources with "git apply", which misreads the paths when it finds this repository around the build
# folder (and fails in a git worktree): GIT_CEILING_DIRECTORIES keeps git from looking there.
# OpenCV and wxWidgets compile the time of the build in: they get the release's own (see build-engine.sh).
sudo -n docker run --rm -u "$(id -u):$(id -g)" -e CMAKE_BUILD_PARALLEL_LEVEL="$JOBS" -e GIT_CEILING_DIRECTORIES=/repo \
  -e SOURCE_DATE_EPOCH="$(git -C "$ROOT/third_party/bambustudio" log -1 --format=%ct)" \
  -v "$ROOT:/repo" -w /repo "$STUDIO_IMAGE" bash -c "
    set -e
    [ $ARCH = aarch64 ] && export PKG_CONFIG=/repo/engine/tools/pkg-config-arm64
    if [ $ARCH = aarch64 ]; then bash engine/x86-conversions/build.sh; fi
    export CC=$ARCH-linux-gnu-gcc-13 CXX=$ARCH-linux-gnu-g++-13
    # Configure from the build folder. Upstream asks git, from the current folder, whether this is a repository, and
    # writes its patch commands to match; the patches themselves are applied below GIT_CEILING_DIRECTORIES, where there
    # is none. From /repo a normal clone answers yes (a ceiling never hides the current folder) and a worktree no.
    mkdir -p build/$ARCH/deps && cd build/$ARCH/deps
    cmake -S /repo/third_party/bambustudio/deps -B /repo/build/$ARCH/deps -G Ninja -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
      -DDESTDIR=/repo/build/$ARCH/deps/destdir -DDEP_DOWNLOAD_DIR=/repo/build/downloads \
      -DDEP_BUILD_WXWIDGETS=ON -DDEP_WX_GTK3=ON -DDEP_BUILD_GLFW=OFF -DDEP_BUILD_FFMPEG=OFF -DDEP_BUILD_LIBHARU=OFF -DDEP_BUILD_TIFF=OFF $TOOLCHAIN
    cd /repo
    # Libraries the recipes take from the system (when found) have no dep_ target: build the ones that exist.
    have=\$(ninja -C build/$ARCH/deps -t targets all | cut -d: -f1)
    want=''; for t in $TARGETS; do echo \"\$have\" | grep -qx \$t && want=\"\$want \$t\"; done
    echo \"Building:\$want\"
    # Two that others use without waiting for them: FreeType's recipe embeds a second copy of zlib when it isn't there
    # yet, and wxWidgets leaves out what needs curl, which the engine's sources don't compile without.
    for t in dep_ZLIB dep_CURL; do case \" \$want \" in *\" \$t \"*) cmake --build build/$ARCH/deps --target \$t ;; esac; done
    cmake --build build/$ARCH/deps --target \$want"
"$ROOT/engine/tools/check-nlopt.sh" "$ROOT/build/$ARCH/deps"
if [ "$ARCH" = x86_64 ]; then "$ROOT/engine/tools/check-wxwidgets.sh" "$ROOT/build/$ARCH/deps"; fi
