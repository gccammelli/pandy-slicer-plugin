"""Every slicing option Bambu Studio defines, read from upstream's PrintConfig.cpp (the PrintConfigDef, where each
option is declared with `def = this->add("key", coType)` followed by its limits and choices). Writes schema.json:
key -> {type, min, max, enum, mode}. The sweeps in cases.py derive their values from it, so "every setting" means
every option in this list, and the list itself is reviewable. It stops when a choice (coEnum) comes out without its
list, a limit isn't a number or a constant it knows, or a text is broken."""
import json
import re
import sys
from pathlib import Path

ADD = re.compile(r'def\s*=\s*this->add(?:_nullable)?\(\s*"([A-Za-z0-9_]+)"\s*,\s*(co[A-Za-z]+)\s*\)')


TEXT = r'(?:u8)?"(?:[^"\\]|\\.)*"'
TEXTS = rf'{TEXT}(?:\s*{TEXT})*'  # C++ joins literals that follow each other; u8 is how OrcaSlicer writes units


def unescape(text: str) -> str:
    """A C string literal's escapes read, and the rest kept as it is. Decoding the whole literal with "unicode_escape"
    reads its UTF-8 bytes one character each: "°" came out as "Â°" and "mm²" as "mmÂ²"."""
    return re.sub(r"\\(?:x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|[0-7]{1,3}|.)", lambda m: m.group(0).encode().decode("unicode_escape"), text)


def literal(source: str) -> str:
    """The text of one or more C string literals in a row."""
    return "".join(unescape(t.removeprefix("u8")[1:-1]) for t in re.findall(TEXT, source))


def choices(body: str, name: str, known: dict) -> list:
    """The option's enum_values or enum_labels: added one by one, set as one list, or taken over from another option."""
    if other := re.search(rf'def->{name}\s*=\s*(\w+)->{name}\s*;', body):
        return known.get(other[1], {}).get(name, [])
    if whole := re.search(rf"def->{name}\s*=\s*\{{((?:{TEXT}|[^\"}}])*)\}}", body):
        return [literal(t) for t in re.findall(TEXTS, whole[1])]
    return [literal(t) for t in re.findall(rf'def->{name}\.(?:push_back|emplace_back)\(\s*(?:_?L\(\s*)?({TEXTS})', body)]


NUMBER = r"[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?|[0-9]+\."


def constants(src: str) -> dict:
    """The numbers upstream names, "const int max_temp = 360;". One with two values isn't known."""
    found = {}
    for name, value in re.findall(rf"\bconst(?:expr)?\s+(?:int|float|double)\s+(\w+)\s*=\s*(-?(?:{NUMBER}))f?\s*;", src):
        found.setdefault(name, set()).add(float(value))
    return {name: values.pop() for name, values in found.items() if len(values) == 1}


def limit(key: str, name: str, value: str, known: dict) -> float:
    """What "def->min = ...;" says. The app and the sweeps go by it, so one that can't be read stops here."""
    m = re.fullmatch(rf"([-+]?)\s*(?:({NUMBER})[fF]?|(\w+))", value)
    if not m or m[3] and m[3] not in known:
        raise SystemExit(f"{key}: {name} is {value!r}, which schema.py doesn't read")
    number = float(m[2]) if m[2] else known[m[3]]
    return -number if m[1] == "-" else number


def parse(src: str) -> dict:
    out = {}
    known = {}  # of options kept in a variable, "auto def_top_fill_pattern = def = this->add(...)": their choices
    named = constants(src)
    marks = list(ADD.finditer(src))
    for i, m in enumerate(marks):
        body = src[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(src)]
        # Stop at the end of the function holding the definitions.
        body = body.split("\n}\n", 1)[0]
        body = body.split("this->add", 1)[0]  # an option whose name is put together in a loop
        key, typ = m.group(1), m.group(2)
        e = {"type": typ}
        for name in ("min", "max"):
            mm = re.search(rf"def->{name}\s*=\s*([^;]+?)\s*;", body)
            if mm:
                e[name] = limit(key, name, mm[1], named)
        lists = {name: choices(body, name, known) for name in ("enum_values", "enum_labels")}
        if variable := re.search(r"(\w+)\s*=\s*$", src[:m.start()][-200:]):
            known[variable[1]] = lists
        enum, labels = lists.values()
        if enum:
            e["enum"] = enum
            if len(labels) == len(enum):
                e["enum_labels"] = labels
        for name in ("label", "full_label", "category", "tooltip", "sidetext"):
            mm = re.search(rf'def->{name}\s*=\s*(?:_?L\(\s*)?({TEXTS})', body)
            if mm:
                e[name] = literal(mm[1])
        mode = re.search(r"def->mode\s*=\s*(com[A-Za-z]+)", body)
        if mode:
            e["mode"] = mode.group(1)
        if re.search(r"def->readonly\s*=\s*true", body):
            e["readonly"] = True
        out.setdefault(key, e)
    return out


def check(schema: dict):
    """Fails when a choice has no list: the app could only offer it as a text to type. And when a text is broken."""
    empty = sorted(k for k, v in schema.items() if v["type"].startswith("coEnum") and not v.get("enum"))
    if empty:
        raise SystemExit(f"Choices filled in a way schema.py doesn't read: {', '.join(empty)}")
    check_texts(schema)


def check_texts(value):
    """Fails on UTF-8 read one byte at a time, "Â°" for "°": upstream's English texts have none of these letters."""
    if broken := re.findall(r'[^"]{0,20}[ÂÃâ][\u0080-\u00bf\u20ac][^"]{0,10}', json.dumps(value, ensure_ascii=False)):
        raise SystemExit(f"Texts whose UTF-8 was read wrongly: {broken[:5]}")


if __name__ == "__main__":
    src = Path(sys.argv[1]).read_text(encoding="utf-8")
    schema = parse(src)
    check(schema)
    Path(sys.argv[2]).write_text(json.dumps(schema, indent=1, sort_keys=True), encoding="utf-8")
    print(f"{len(schema)} options -> {sys.argv[2]}")
