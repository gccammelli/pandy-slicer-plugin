# Equivalence tests: is the phone's G-code Bambu Studio's G-code?

> **Historical results are invalid for the named presets.** Before input format 3, the CLI received
> inherit-only presets and silently used fallback values. Format 3 resolves profiles explicitly, validates
> effective output settings, and invalidates the old caches. Only results regenerated with format 3 apply.

The claim the Pandy Slicer plugin makes, and these tests check: **for the same plate and settings, the engine writes the same
G-code as the official Bambu Studio 02.09.02.65, byte for byte**, on every Bambu printer and for every print setting.

## What is compared

* **Reference**: the official Bambu Studio AppImage, in Pandy Slicer's Docker image (its Dockerfile pins the
  download's SHA-256), run as Pandy Slicer runs it.
* **Candidates**: the engine built for x86-64 (checks the build method against the AppImage), the arm64 engine under
  QEMU, and the arm64 engine on real phones over adb (`run.py check --candidate device:SERIAL`), the same file the app
  ships (`engine/package-android.sh`).
* **Inputs**: every case is a plain 3MF of generated models or the reference's bundled Benchy (`pandy_equiv/models.py`),
  plus complete system presets resolved through their inheritance and includes, with the case's changes applied, and the command line
  `--load-settings machine.json;process.json --load-filaments … --arrange 0 --wipe-tower-x=… --wipe-tower-y=… --slice 0 --export-3mf out.gcode.3mf model.3mf`.
  Since input format 4 the plate is sliced as placed; before, the slicer rearranged it first.
  The app builds slice jobs the same way (`shared/…/slicer/Job.kt`).
* **Verdict**: every `Metadata/plate_N.gcode` must be byte-identical for a byte-identical pass. Nothing in the G-code is normalised. A case
  where the reference refuses the settings passes only if the candidate refuses them with the same return code.
  Other files of the 3MF are compared too and reported; only their creation dates are normalised (`compare.py`).
  Successful outputs must also confirm their effective printer, process, filament and requested override settings.
  The matrix distinguishes exact byte matches (green), geometry within observed reference variation (dark green),
  support-only differences (light green), small bounded model changes (yellow), significant differences or failed checks
  (red), matching refusals (green), and unverified cases (grey). Geometric similarity is not byte equality.
  The checks deliberately fail a successful slice when a requested override was silently changed or clamped, even if
  both engines make the same change; that outcome does not prove the requested settings were applied.

### Matrix tiers and limits

Fuzzy skin is excluded from the matrix because its surface texture is intentionally random; the `smoke` suites compare it
with the random numbers fixed (see Determinism). Saved fuzzy-skin
outputs and the optional texture diagnostic remain available; the general smoke suite still exercises this setting.

Light green requires all model features and extrusion amounts to stay within observed official variation; support paths
may differ. A candidate that drops all support present in a reference is not light green; light green does not certify that a
different support arrangement will work. Yellow requires model changes to be limited to internal infill, floating vertical shell, or surface
paths: continuous-path distances are at most 0.4 mm for internal paths or 0.02 mm for surfaces; per-layer surface bounds
may differ by at most 0.02 mm; and material for each changed feature must be present on both sides and differ by no
more than 5% or the observed official variation (with a 0.002 mm filament noise allowance). Unrecognized features,
larger changes, missing material, differing layer counts or Z positions beyond 0.001 mm, and incompatible settings are red. These are conservative screening limits, not
proof of visual or mechanical equivalence. Numerical comparison bounds still apply. Matching refusals
are green because both engines rejected the settings with the same error code; their details distinguish them
from byte-identical sliced outputs. Missing evidence is light grey.
Gap infill uses the strict surface limits, since it can form narrow visible features; it does not receive the
larger internal-infill allowance. Micron-scale gap-infill arc differences with matching material are therefore
eligible for a small-difference tier, while missing or displaced thin features still fail.

The matrix now compares continuous line and arc geometry (`pandy_equiv/toolpaths.py`), rather than nearest sample
points 0.1 mm apart. Point-to-path distances are analytic; adaptive source intervals use a Lipschitz upper bound
to bound the maximum-distance error to 0.0005 mm. Collinear and co-circular interval coverage detects identical
paths regardless of segmentation or direction. Arc coordinates are interpreted as nominal I/J circles plus the
specified rounded endpoint. Unsupported arc modes fail closed as unverified. `geometry.py` remains a sampled
exploratory report, not the matrix's verdict implementation.
The observed-variation tier retains a 0.01 mm comparison allowance above the measured official envelope;
the independent absolute contour, dimension and material limits still apply.

Relocated seam gaps can be yellow when both outputs have the same number of matching configured gaps (within
0.002 mm), closing only those gaps produces contours within 0.02 mm, completed contour bounds agree within
0.002 mm, and wall extrusion differs by at most 0.5% (with a 0.00002 mm filament noise allowance). These diagnostic
closures never modify G-code. A changed hole size or an unexpectedly large gap is not accepted as a seam change.

Every successful candidate also receives bounded safety checks based on the plugin's checks. The matrix requires
homing before an explicit levelling command and a first-layer marker, and checks nozzle, bed and chamber temperature
limits, including compact heater commands and wait targets. A failed check is red even when G-code bytes match. These checks do not
detect every hazardous path, collision or printer-specific limit and do not establish that a print is safe.

### Benchy provenance

The `benchy` case uses `resources/model/3DBenchy.stl` from the pinned official reference image. Its SHA-256 is
`bda2c80f10195078cbca11753584087341ec13d530ac9282482bcebf6de9c59b`; a different or missing file fails the test.
The original 3DBenchy was designed by Daniel Norée for Creative Tools; the current [3DBenchy license](https://www.3dbenchy.com/license/)
is CC0 1.0. The test imports the mesh at its original size and centres it on the plate.

## Suites

| Suite | Cases | What |
|---|---|---|
| `smoke` | 37 | every Bambu printer model with its default process and PLA; supports (tree, normal), vase mode, sequential printing, ironing, fuzzy skin, Arachne/classic walls, two and four coloured filaments, a filament with settings of its own, H2D and X2D two nozzles (chosen by the engine and by the user) |
| `smoke-stable` | 36 | the `smoke` cases, except the X2D that prints two filaments (see Determinism), with floating-shell detection off (`detect_floating_vertical_shell`): the official build gives the same bytes every time, so every case must be `pass` on every run (see Determinism); another output of the official build doesn't count, nor a refusal by both. The merge gate compares the phone build on the case left out with the default settings |
| `benchy` | 1 | the reference's hash-verified 3DBenchy on X1 Carbon, standard PLA settings |
| `sweep` | 1001 | every process and filament option of `schema.json` (extracted from upstream `PrintConfig.cpp`), one at a time, at each interesting value: both booleans, every enum choice, min, max, values around the default |
| `random:SEED:N` | N | N seeded combinations of 12 changed settings on 1-3 random models and a random printer; a seed re-runs exactly |

## Determinism (read this before reading a report)

**The official Bambu Studio is not deterministic.** Slicing the same input twice gives different G-code: in the
first run of the smoke suite, 18 of 26 cases differed between two runs of the official build itself, in
toolpath order, loop start points, fan speeds and estimates. It stays nondeterministic pinned to one CPU, with
address-space randomisation off, a frozen clock (libfaketime) and fixed `getrandom()` output (the last two only make
it rarer). So "byte-identical to Bambu Studio" can only mean: identical to *an* output Bambu Studio produces for that
input. The tests therefore:

1. pin every run (reference and candidates) to one CPU, where variation is smallest;
2. record the reference's own variation: `run.py check --candidate reference` slices every case again with the
   official build and reports which cases it fails to reproduce;
3. for those cases, accept a candidate output only if it equals one of the reference outputs seen (`--ref-runs N`
   collects N reference outputs per case).

The engine runs Bambu Studio's code unchanged, so it inherits this variation rather than adding to it. A few official
runs don't show all of it: two cases whose first 20 official runs all repeated each other gave an engine output that
the official build produced only 4 times in 150 more.

`distribution.py` makes the comparison directly: it slices one case N times with each and compares the sets of
outputs. **Historical fallback-profile result, not evidence for the named presets:** the first result (A1 mini, feature plate, N = 20, x86-64 engine) was that the official build gave 11 distinct outputs,
the engine 8; 7 are shared, the most frequent one is the same on both (5 runs each), and 17 of the engine's 20 runs
are byte-identical to an output of the official build.

On a phone (Sony Xperia 10 IV, arm64, X1 Carbon feature plate, N = 20): with the first arm64 build no phone output
matched any official one: Eigen's ARM code used fused multiply-add instructions, which round differently from x86-64.
Built without them (`engine/toolchains/aarch64-linux-gnu.cmake`), 19 of the phone's 20 slices are byte-identical to
an output of the official build, sharing 5 variants with it.

### What we know about the cause

**The variation comes from floating-shell detection.** Measured on 02.09.02.65 with the x86-64 engine, 10 engine runs
and 20 official runs of each smoke case:

* With default settings 29 of the 30 cases other than fuzzy skin (then without fixed numbers) matched an official output at least once in 10 runs,
  and the last one (five objects) in 11 of 40 more. Fuzzy skin is random and never matched, nor did the official build
  match itself. An engine run matched one of the official runs less often than an official run matched another one: 74%
  against 79% (p = 0.07). Which variant comes up depends on memory contents, so two builds needn't favour the same ones.
* The runs that matched nothing, on either side, had the same temperatures, tool changes, start and end G-code and
  settings. The paths of "Floating vertical shell" differed, and with them the order in which a layer's features and
  objects are printed, speeds, fan and estimates.
* With `detect_floating_vertical_shell` off, all 30 cases were byte-identical in 5 runs out of 5, and the official
  build gave one output per case. That is the `smoke-stable` suite: use it to decide whether an engine is right.
* **An X2D that prints two filaments is compared less strictly.** With the detection off the official build's own output
  varies there from run to run: 8 different outputs in 20 runs, 10 with the x86-64 engine, the two most common the same on
  both. We don't know the cause. That plate is therefore only in `smoke`, where one match with any official output is
  enough, and never has to match five times out of five. The merge gate slices `smoke` with the x86-64 engine only, so the
  arm64 build that ships isn't compared on this plate. With default settings 6 of 10 engine runs matched one of 20 official
  ones; two of the three other outputs also differed in 24 extrusion or retraction lines and 0.09 mm of filament, as
  official outputs do among themselves.
* The arm64 engine on a phone (OnePlus 3) gives the same picture: identical with that detection off, and with it on, every
  miss differs in those paths and what follows from them. It hits an official output less often, 72% against 81% (five
  objects left out), so it favours other variants than the official build does.

That detection reads memory it has already freed ([the investigation](../docs/equivalence/floating-shell-memory.md)); the
code is unchanged in 02.09.02.65.

**Fuzzy skin is random on purpose.** Upstream moves the outer wall by numbers from a generator that it seeds once from
`std::random_device` (`FuzzySkin.cpp`). The case with fuzzy skin therefore runs three times, with seeds 1, 2 and 3, and
the programs in `pandy_equiv/fixed_random/` give both sides that number and change nothing else. With each seed the G-code
must be the same byte for byte. With another seed the outer walls must differ, on both sides, so the numbers arrive and do move the wall. Both
programs write the seed they gave to a file, and a slice in which it wasn't used exactly once fails.

The phone's engine gets the number another way than the PC builds, because it is linked statically: no library can be loaded
into it, and its file isn't changed. `fixed_random.c` is a library that answers for `std::random_device` in the official build and
the PC engine. `trace_random.c` runs the phone's engine, emulated or on a phone, and answers the one `getrandom()` call for 4
bytes that `std::random_device` makes there, before the kernel would. None of this is in the app.

**A prime tower varies too, on some printers.** The cases that give each object its own filament print one ("two
filaments" doesn't: both of its objects use the first). Tried on 02.09.02.65 with a cube and a cylinder of one filament
each and that detection off, 6 official and 6
engine runs per printer: on the H2D all were byte-identical, but on the X2D the official build gave 4 outputs and on the
H3C 5. The engine gave some of the same ones. On the X2D only lines of the tower differ: where the nozzle enters it, and
the travel after that. On the H3C a few lines of the bridge and the top surface follow. Such a plate can't go into
`smoke-stable` for those two printers.

Slicing is single-threaded when pinned to one CPU (the only other thread starts at exit), and the variation stays
with the clock frozen, `getrandom` and `std::random_device` fixed, ASLR off, a fixed hostname and fixed file dates.
Valgrind finds uninitialised reads in upstream's G-code generation, a sign the remaining randomness comes from
memory contents (the kernel seeds every process's stack with random bytes):

* `GCodeWriter::m_last_bed_temperature` is never initialised (its initialiser is commented out in
  `GCodeWriter.hpp`). The first-layer bed temperature command is skipped when the garbage equals the temperature.
* `RetractWhenCrossingPerimeters::m_layer` is never initialised before its first comparison.
* `PartPlateList` fields are printed into the 3MF's plate metadata uninitialised.

These are upstream bugs; the engine keeps them, so it behaves as the official build does.

## Run

```
# pandy-slicer's Dockerfile pins the official release: use the checkout (its main) that has this version.
sudo docker build -t pandy-studio-reference:02.09.02.65 ../pandy-slicer/pandy_slicer
python3 run.py profiles
python3 run.py check --suite smoke --candidate x86_64
# The arm64 engine, emulated: /usr/bin/qemu-aarch64-static, or the file PANDY_QEMU names.
PANDY_QEMU=/path/to/qemu-aarch64-static python3 run.py check --suite smoke-stable --candidate aarch64
python3 run.py check --suite benchy --candidate device:SERIAL --package ../build/aarch64/package --ref-runs 5
python3 run.py check --suite sweep --candidate device:SERIAL --package ../build/aarch64/package
```

Reports land in `build/equiv/<run>/report.md` (one row per case: status, G-code SHA-256 of both sides, timings) with
`results.jsonl` holding every detail, including the first differing line of any failure.

The matrix includes a successful 100% infill column using Bambu's `zig-zag` (rectilinear) pattern, alongside the
original invalid 100%-grid rejection column. Use `matrix.py run --device SERIAL --columns 'solid rectilinear'`
to run a selected column. `matrix.py reclassify` verifies input identity, engine/resources/reference identity,
and effective settings before recomputing cached outcomes with the current comparator; it does not slice again.

`yellow_diagnostics.py` inventories the saved yellow cases and can inspect a specified layer and feature.
Its optional loop-gap completion is diagnostic only: it reports material differences separately and never changes
a matrix grade. See [the yellow investigation](../docs/equivalence/difference-investigation.md#yellow-case-investigation)
for commands, repeated-reference evidence and remaining engine traces.

`heap_probe.py` reproduces the [floating-shell memory investigation](../docs/equivalence/floating-shell-memory.md)
using isolated official runs with explicitly recorded allocator settings. These runs never enter the ordinary
matrix reference population or alter its grades.
