# The slicing engine

The Pandy Slicer plugin slices with **Bambu Studio's own command-line slicer**, `src/BambuStudio.cpp` of Bambu Studio
02.09.02.65 (tag `v02.09.02.65`, commit `7aff212e8ab491fb29065973e65de5e5fe0918b8`), the release Pandy Slicer runs.
Nothing in upstream's source is changed. What differs from Bambu's own Linux build is listed here in full.

## How it is built

| | Official Linux build | Plugin engine |
|---|---|---|
| Source | tag v02.09.02.65 | same tree, unmodified (`third_party/bambustudio`) |
| Compiler | GCC 13.3.0 (Ubuntu 24.04) | same: `gcc-13` / `aarch64-linux-gnu-gcc-13` 13.3.0-6ubuntu2~24.04.1 (`docker/Dockerfile`, which takes every package from Ubuntu's archive as it was on 2026-11-07) |
| Dependencies | `deps/` recipes, versions pinned there | same recipes, same versions (`build-deps.sh`) |
| CMake | `BuildLinux.sh -s`: `-DSLIC3R_STATIC=1 -DSLIC3R_GTK=3 -DBBL_RELEASE_TO_PUBLIC=1 -DBBL_INTERNAL_TESTING=0` | same options, upstream's own `CMakeLists.txt` (`build-engine.sh`) |
| Program | `BambuStudio` target: `BambuStudio.cpp` + all of `libslic3r_gui` | `pandy-engine` target (`engine.cmake`): `BambuStudio.cpp` + the GUI sources the CLI uses (`PANDY_GUI_SOURCES`) |
| Resources | `resources/` in the AppImage | the AppImage's own `resources/`, byte for byte (taken from the pinned image, not git: see below) |
| Display | none on a server: `glfwInit()` fails, no thumbnails | `headless.c` makes `glfwInit()` fail with the same error |

The CLI's code path never needs the desktop interface, but its source includes GUI headers and uses the GUI's plate
code (`slic3r/GUI/PartPlate.cpp`, `PartPlateList`). Those sources are compiled exactly as upstream compiles them
(`pandy_mirror` copies `libslic3r_gui`'s flags, and its precompiled header is force-included as upstream does).
Every other GUI function they reference (windows, OpenGL drawing, cloud) is replaced by a **trap**
(`tools/gen_traps.py`, generated at link time, listed in `build/<arch>/engine/pandy-traps.c`): calling one prints its
name and aborts. A missing GUI function can stop a slice; it can never change one.

wxWidgets is linked for real (Bambu's fork, as the official build links it: static, GTK 3): the GUI headers construct
wx objects at start-up. On arm64 there is no GTK: its functions are traps too.

### Phones

Android runs the arm64 build as a static Linux executable (glibc and libstdc++ linked in, so the C and C++ libraries
are the same code as on Linux, not Android's). It is compiled with `-ffp-contract=off`: GCC fuses `a*b+c` into one
FMA instruction on ARM by default, which x86-64 (no FMA in its baseline instruction set) never does, and fused results
round differently. With it off, every floating-point operation is the same IEEE operation on both.

Two more things make ARM compute as x86-64 does. Without them the phone's G-code differed from the official build's on
18 of the 30 `smoke-stable` plates, always in the same lines:

* **Eigen's order of operations** (`eigen-x86-order.h`, included ahead of every C++ source). Eigen's ARM code adds the
  four numbers of a packet in another order than its x86-64 code, and lacks its versions of quaternion products and 4x4
  inverses. The last digit then rounds differently: 0.02686 mm of filament instead of 0.02685.
  `tests/eigen-parity.sh` compares about 150 kinds of operation bit for bit.
* **Numbers that don't fit** (`x86-conversions/`, a compiler plugin). Upstream's tree supports look for the two points of
  an overhang that are farthest apart and keep the largest squared distance, about 700 billion, in a 32-bit integer.
  C++ doesn't define what that gives. On x86-64 it is the lowest integer, so every later pair counts as farther; on ARM
  it is the highest, so none does. The support tips started elsewhere, and 1,600 of the plate's 30,000 lines differed.
  The plugin puts a range check around every conversion to an integer, so that ARM gives x86-64's value, wherever the
  next such overflow is. `x86-conversions/test.sh` compares it with the same code built for x86-64, and the build fails
  if a conversion in the finished engine didn't go through the plugin and has no reason in `x86-conversions/check.py`.
  `package-android.sh` only takes the engine file that passed this check. OrcaSlicer's build, with Clang, has no such
  plugin.
  Known limit: loops over `uint32` that the official build vectorises give other values than its single conversions for
  numbers outside -2^31 to 2^32; the plugin gives the latter.

### Maths library

The C maths functions (`sin`, `atan2`, `pow`, ...) come from glibc 2.39, the version the official build runs on
(Ubuntu 24.04). arm64 glibc gives bit-identical results to x86-64 glibc for all of them except eight, found with
`tests/libm-parity.c` (2 million inputs per function, run on a phone against x86-64): `hypot`, `cbrt`, `pow` and
the single-precision `tanf`, `asinf`, `acosf`, `atanf`, `atan2f`. For those the engine links glibc 2.39's own C
source compiled the way x86-64 compiles it (`x86-libm/`, about 40 KB): no x86 code and no emulation, the same source
with the same floating-point choices. All 29 tested functions are then bit-identical, except that an invalid
operation's NaN is `-nan` on x86-64 and `nan` on ARM (each processor's default NaN).

The glibc source download is pinned by SHA-256 (`build-engine.sh`). When the official build moves to another
glibc, rebuild `x86-libm` from that version and rerun the parity test.

### Android's sandbox

Android runs apps under a seccomp filter that refuses some system calls glibc makes (`set_robust_list`, `rseq`,
`clone3`, ...). On a kernel without them glibc gets `ENOSYS` and carries on; the filter kills the process instead.
`android-start.c` (the entry point, before glibc starts) answers them with `ENOSYS`; `android-location.c` logs any
refused call, makes `clone3` report `ENOSYS` (glibc then uses `clone`), and lets `PANDY_ENGINE_HOME` say where
`resources/` is (Android installs the executable read-only, with no room beside it). None of this touches slicing.

### Why the resources come from the AppImage

The official release's `resources/` is not git's: `profiles/BBL.json` lists presets in a different order and
`cli_config.json` differs in its trailing newline. The engine ships the release's files so that every profile byte
the slicer reads is the release's.

## Equivalence

`docs/equivalence/README.md` is the report: every reference model under every printer and setting tested, sliced on
a phone and by the official build, with the result of each.

## Build

```
sudo docker build -t pandy-studio-build engine/docker
engine/build-deps.sh x86_64 && engine/build-engine.sh x86_64      # desktop build, to test against the AppImage
engine/build-deps.sh aarch64 && engine/build-engine.sh aarch64    # phone build
engine/package-android.sh                                          # build/android-engine/ for the app
```

The scripts refuse an image that wasn't built from the current `engine/docker/Dockerfile`, of which the image keeps a
copy. `STUDIO_IMAGE` names another image than `pandy-studio-build`.
