#!/usr/bin/env python3
"""Fails unless every conversion of floating-point numbers to integers in the finished arm64 engine went through the
plugin, or is in the list below with the reason why it needn't, and unless every C++ source of the slicer itself was
compiled with eigen-x86-order.h. Runs in the build container, from /repo.
Usage: check.py <linker map> <engine>"""
import hashlib
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

NM = "aarch64-linux-gnu-"
CONVERT = re.compile(r"\t(fcvt[zanmp][su]|fjcvtzs)\t")
SECTION = ".note.pandy.x86conv"
MARK = "x86conv " + hashlib.sha256(Path(__file__).with_name("plugin.cc").read_bytes()).hexdigest()[:16]  # as build.sh
OLD = "x86conv of another version"
LATE = re.compile(r"\.ltrans\d*\.ltrans\.o$")  # the linker's temporary file for what is compiled at link time
# Object files the plugin didn't compile: (archive, member): how many conversions, and why ARM may do them its own way.
ANGLE = "glibc, reduces an angle to a quarter turn: the number of quarter turns, which it keeps within range"
TABLE = "glibc, looks up a table: the index, from a number it has already limited"
SIZES = "the C++ library, sizes from a number of elements or a growth factor: far below the limit"
UNGUARDED = {
    ("libm-2.39.a", "branred.o"): (1, ANGLE), ("libm-2.39.a", "s_tan.o"): (3, ANGLE),
    ("libm-2.39.a", "s_cosf.o"): (1, ANGLE), ("libm-2.39.a", "s_sinf.o"): (1, ANGLE), ("libm-2.39.a", "s_sincosf.o"): (1, ANGLE),
    ("libpandy-x86libm.a", "k_tanf.o"): (1, ANGLE), ("libpandy-x86libm.a", "s_tanf.o"): (1, ANGLE),
    ("libm-2.39.a", "e_atan2.o"): (3, TABLE), ("libm-2.39.a", "s_atan.o"): (2, TABLE), ("libm-2.39.a", "s_expm1.o"): (1, TABLE),
    ("libm-2.39.a", "e_exp.o"): (1, TABLE), ("libm-2.39.a", "e_expf.o"): (1, TABLE), ("libm-2.39.a", "e_powf.o"): (1, TABLE),
    ("libstdc++.a", "fs_path.o"): (3, SIZES), ("libstdc++.a", "hashtable_c++0x.o"): (4, SIZES), ("libstdc++.a", "memory_resource.o"): (6, SIZES),
}
# Conversions in ARM's own instructions, written so in the source, by a part of the source file's path.
UNTOUCHED = {
    "opencv": "OpenCV, for the pictures of painted models: pixel values and picture sizes, which fit 32 bits",
}


def output(*args) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout


def members(map_file: Path):
    """The object files the linker put into the engine: (path, None) or (archive, member)."""
    text = map_file.read_text(errors="replace")
    text = text[text.index("Linker script and memory map"):]
    found = set()
    for m in re.finditer(r"^ \.text\S*\s+0x[0-9a-f]+\s+0x([0-9a-f]+)\s+(\S+?)(?:\(([^)]+)\))?$", text, re.M):
        if int(m[1], 16):
            found.add((m[2], m[3]))
    # Long section names put the numbers on the next line.
    for m in re.finditer(r"^ \.text\S*\n\s+0x[0-9a-f]+\s+0x([0-9a-f]+)\s+(\S+?)(?:\(([^)]+)\))?$", text, re.M):
        if int(m[1], 16):
            found.add((m[2], m[3]))
    return found


def eigen_missing(used) -> list:
    """The C++ object files of the slicer itself (relative paths: not the dependencies') that lack the header's note."""
    own = sorted({(p, m) for p, m in used if not p.startswith("/") and re.search(r"\.(cpp|cc|cxx)\.o$", m or p)}, key=str)
    if len(own) < 100:
        raise SystemExit(f"Only {len(own)} object files of the slicer in the linker map: check.py no longer reads it")
    noted, missing = {}, []
    for path, member in own:
        if path not in noted:
            text = output(NM + "objdump", "-h", path)
            current, have = None, set()
            for line in text.splitlines():
                if ":     file format" in line:
                    current = line.split(":")[0].strip() if path.endswith(".a") else None
                elif " .note.pandy.eigen " in line:
                    have.add(current)
            noted[path] = have
        if member not in noted[path]:
            missing.append(f"{path}({member})" if member else path)
    return missing


def link_time(map_file: Path):
    """The members compiled when the engine is linked (LTO), of every archive the linker read. Their machine code comes
    from a temporary file, but the plugin had its turn when they were compiled, or it didn't."""
    text = map_file.read_text(errors="replace")
    for path in sorted(set(re.findall(r"^LOAD (\S+\.(?:a|o))$", text, re.M))):
        if LATE.search(path):
            continue
        with open(path, "rb") as f:
            if f.read(4) not in (b"!<ar", b"\x7fELF"):
                continue  # libm.a is a text that names the real libraries; they are listed too
        member, lto = None, set()
        for line in output(NM + "objdump", "-h", path).splitlines():
            if ":     file format" in line:
                member = line.split(":")[0].strip() if path.endswith(".a") else None
            elif " .gnu.lto_" in line:
                lto.add(member)
        if lto:
            yield path, lto


def scan(path: str):
    """Per member of an archive (or the object itself, as None): conversions counted, and the plugin's notes. An archive
    can hold several members of one name: they are taken together, and only marked if each of them is by this plugin."""
    counts, notes, copies, current = defaultdict(int), defaultdict(list), defaultdict(int), None
    archive = path.endswith(".a")
    for line in output(NM + "objdump", "-d", "--no-show-raw-insn", path).splitlines():
        if archive and ":     file format" in line:
            current = line.split(":")[0].strip()
            copies[current] += 1
        elif CONVERT.search(line):
            counts[current] += 1
    current, texts = None, defaultdict(bytes)
    listing = subprocess.run([NM + "objdump", "-s", "-j", SECTION, path], capture_output=True, text=True).stdout
    for line in listing.splitlines():
        if archive and ":     file format" in line:
            current = line.split(":")[0].strip()
        elif m := re.match(r" [0-9a-f]+ ((?:[0-9a-f]{2,8} ?){1,4})", line):
            texts[current] += bytes.fromhex(line[line.index(" ", 1) + 1:][:35].replace(" ", ""))
    for k, b in texts.items():
        found = [t.decode() for t in b.split(b"\0") if t]
        marks = [t for t in found if t.startswith("x86conv ")]
        mark = MARK if marks.count(MARK) >= max(1, copies[k]) else OLD if set(marks) - {MARK} else None
        notes[k] = ([mark] if mark else []) + [t for t in found if t not in marks]
    return counts, notes


def main():
    map_file, engine = (Path(a).resolve() for a in sys.argv[1:3])
    os.chdir(map_file.parent)  # the map names the slicer's own object files from here
    used = members(map_file)
    if len(used) < 100:
        raise SystemExit(f"Only {len(used)} object files in the linker map: check.py no longer reads it")
    bad, excused, guarded, untouched = [], defaultdict(int), 0, defaultdict(set)
    without = eigen_missing(used)
    if without:
        raise SystemExit("Compiled without engine/eigen-x86-order.h: " + ", ".join(without[:10]) + (f" and {len(without) - 10} more" if len(without) > 10 else ""))

    def stale(path, member):
        bad.append(f"{path}{f'({member})' if member else ''}: compiled with another version of the plugin; delete build/aarch64/deps and engine, and build again")

    def marked(path, note):
        """What the note of a file says that the plugin compiled."""
        for t in note[1:]:
            what, _, source = t.removeprefix("untouched ").partition(" ")
            reason = next((r for k, r in UNTOUCHED.items() if k in source.lower()), None)
            (untouched[reason].add(what) if reason else bad.append(f"{source}: {what} is left as ARM does it ({Path(path).name})"))

    late = {(p, m) for p, m in used if LATE.search(p)}
    for path, lto in link_time(map_file) if late else ():
        notes = scan(path)[1]
        for m in lto:
            if MARK in notes.get(m, []):
                marked(path, notes[m])
            elif OLD in notes.get(m, []):
                stale(path, m)
            else:
                bad.append(f"{Path(path).name}({m}): compiled at link time, and the plugin has not seen it")
        print(f"  {Path(path).name}: {len(lto)} object files finished at link time")
    used -= late
    for path in sorted({p for p, _ in used}):
        counts, notes = scan(path)
        name = Path(path).name
        for member in (m for p, m in used if p == path):
            n, note = counts.get(member, 0), notes.get(member, [])
            if MARK in note:
                guarded += n
                marked(path, note)
            elif OLD in note:
                stale(path, member)
            elif n:
                allowed, reason = UNGUARDED.get((name, member), (0, None))
                if n <= allowed:
                    excused[f"{name}({member}): {reason}"] += n
                else:
                    bad.append(f"{name}({member}): {n} conversions the plugin has not seen, {allowed} explained")
    total = sum(1 for l in output(NM + "objdump", "-d", "--no-show-raw-insn", str(engine)).splitlines() if CONVERT.search(l))
    print(f"{total} conversion instructions in the engine; {guarded} in object files the plugin compiled")
    for k, n in sorted(excused.items()):
        print(f"  {n:4} not guarded: {k}")
    for reason, what in untouched.items():
        print(f"       as ARM does them ({', '.join(sorted(what))}): {reason}")
    if bad:
        print("\n".join(sorted(set(bad))))
        raise SystemExit("Conversions that may differ from x86-64: compile them with the plugin, or explain them in check.py")


if __name__ == "__main__":
    main()
