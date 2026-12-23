#!/usr/bin/env python3
"""Fails unless every conversion of floating-point numbers to integers in the finished arm64 engine went through the
plugin, or is in the list below with the reason why it needn't. Runs in the build container, from /repo.
Usage: check.py <linker map> <engine>"""
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

NM = "aarch64-linux-gnu-"
CONVERT = re.compile(r"\t(fcvt[zanmp][su]|fjcvtzs)\t")
SECTION = ".note.pandy.x86conv"
MARK = "x86conv 1"
# Object files the plugin didn't compile, by archive (or archive:member): why their conversions are harmless.
UNGUARDED = {
    "libm-2.39.a": "glibc: its functions convert numbers they have already checked; lrint, lround and the like are replaced where they are called",
    "libc.a": "glibc: printf and strtod, checked before converting",
    "libgcc.a": "the compiler's helpers for 128-bit numbers",
    "libpandy-x86libm.a": "glibc's own source for x86-64 (engine/x86-libm)",
    "libstdc++.a": "the C++ library: hash table sizes and streams",
    "libgmp.a": "exact arithmetic: converts numbers it has already scaled",
    "libmpfr.a": "exact arithmetic: converts numbers it has already scaled",
    "libcrypto.a": "OpenSSL from Ubuntu: MD5 of the G-code",
    "libssl.a": "OpenSSL from Ubuntu: never called",
}
# Conversions in ARM's own instructions, written so in the source, by a part of the source file's path.
UNTOUCHED = {
    "opencv": "OpenCV: reads pictures for painted models, no part of slicing",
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


def link_time(map_file: Path):
    """The members compiled when the engine is linked (LTO), of every archive the linker read. Their machine code comes
    from a temporary file, but the plugin had its turn when they were compiled, or it didn't."""
    text = map_file.read_text(errors="replace")
    for path in sorted(set(re.findall(r"^LOAD (\S+\.(?:a|o))$", text, re.M))):
        if not Path(path).is_file():
            continue
        member, lto = None, set()
        for line in subprocess.run([NM + "objdump", "-h", path], capture_output=True, text=True).stdout.splitlines():
            if ":     file format" in line:
                member = line.split(":")[0].strip() if path.endswith(".a") else None
            elif " .gnu.lto_" in line:
                lto.add(member)
        if lto:
            yield path, lto


def scan(path: str):
    """Per member of an archive (or the object itself, as None): conversions counted, and the plugin's notes. An archive
    can hold several members of one name: they are taken together, and only marked if each of them is."""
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
        marked = found.count(MARK) >= max(1, copies[k])
        notes[k] = ([MARK] if marked else []) + [t for t in found if t != MARK]
    return counts, notes


def main():
    used = members(Path(sys.argv[1]))
    if len(used) < 100:
        raise SystemExit(f"Only {len(used)} object files in the linker map: check.py no longer reads it")
    bad, excused, guarded, untouched = [], defaultdict(int), 0, defaultdict(set)
    late = {(p, m) for p, m in used if re.search(r"\.ltrans\d*\.ltrans\.o$", p)}
    for path, lto in link_time(Path(sys.argv[1])) if late else ():
        notes = scan(path)[1]
        bad += [f"{Path(path).name}({m}): compiled at link time, and the plugin has not seen it" for m in lto if MARK not in notes.get(m, [])]
        print(f"  {Path(path).name}: {len(lto)} object files finished at link time")
    used -= late
    for path in sorted({p for p, _ in used}):
        counts, notes = scan(path)
        name = Path(path).name
        for member in (m for p, m in used if p == path):
            n, note = counts.get(member, 0), notes.get(member, [])
            if MARK in note:
                guarded += n
                for t in note[1:]:
                    what, _, source = t.removeprefix("untouched ").partition(" ")
                    reason = next((r for k, r in UNTOUCHED.items() if k in source.lower()), None)
                    (untouched[reason].add(what) if reason else bad.append(f"{source}: {what} is left as ARM does it ({name})"))
            elif n:
                reason = UNGUARDED.get(name) or UNGUARDED.get(f"{name}:{member}")
                if reason:
                    excused[f"{name}: {reason}"] += n
                else:
                    bad.append(f"{name}({member}): {n} conversions the plugin has not seen")
    total = sum(1 for l in output(NM + "objdump", "-d", "--no-show-raw-insn", sys.argv[2]).splitlines() if CONVERT.search(l))
    print(f"{total} conversion instructions in the engine; {guarded} in object files the plugin compiled")
    for k, n in sorted(excused.items()):
        print(f"  {n:4} not guarded in {k}")
    for reason, what in untouched.items():
        print(f"       as ARM does them ({', '.join(sorted(what))}): {reason}")
    if bad:
        print("\n".join(sorted(set(bad))))
        raise SystemExit("Conversions that may differ from x86-64: compile them with the plugin, or explain them in check.py")


if __name__ == "__main__":
    main()
