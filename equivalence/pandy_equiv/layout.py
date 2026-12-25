"""Bambu Studio's own settings layout: the pages, groups and option order of its process and filament tabs, read
from upstream's Tab.cpp (TabPrint::build, TabFilament::build). The app shows settings in this same arrangement.
Writes layout.json: {"process": [{"page", "groups": [{"title", "options": [...]}]}], "filament": [...]}"""
import json
import re
import sys
from pathlib import Path

# Helpers of Tab.cpp that add one option; a new one goes here (check() finds it).
LINES = "append_multi_nozzle_auto_line|append_nozzle_scaled_option"
# Options the tabs name without showing them: preset lists behind buttons, and one the code only reads.
NOT_SHOWN = {"compatible_printers", "compatible_prints", "handle_hotend_as_extruder"}
TOKEN = re.compile(r'add_options_page\(\s*_?L\("([^"]+)"\)|new_optgroup\(\s*_?L\("([^"]+)"\)'
                   r'|append_single_option_line\(\s*"([A-Za-z0-9_]+)(?:#\d+)?"|get_option\(\s*"([A-Za-z0-9_]+)(?:#\d+)?"'
                   rf'|(?:{LINES})\(\s*optgroup\s*,\s*"([A-Za-z0-9_]+)"')


def body(src: str, func: str) -> str:
    """The source of [func], up to the next function."""
    start = src.index(f"void {func}(")
    return src[start:src.index("\nvoid ", start + 10)]


def inlined(src: str, func: str) -> str:
    """[func]::build() with the helpers it builds pages and groups with written out where it calls them."""
    text = body(src, f"{func}::build")
    # build_filament_page(add_options_page(L("Filament"), "spool")); (since 02.09)
    text = re.sub(r'(build_\w+_page)\((add_options_page\([^;]*?\))\);', lambda m: m[2] + ";" + body(src, f"{func}::{m[1]}"), text)
    # build_aux_fan_group(L("title"), "option", ...): a lambda, one group per call (since 02.09)
    return re.sub(r'= build_aux_fan_group\((L\("[^"]+"\)),([^;]*?)\);',
                  lambda m: f"= new_optgroup({m[1]});" + "".join(f'get_option("{k}");' for k in re.findall(r'"(\w+)"', m[2])), text)


def build(src: str, func: str) -> list:
    pages = []
    for m in TOKEN.finditer(inlined(src, func)):
        page, group, *opts = m.groups()
        k = next(filter(None, opts), None)
        if page:
            pages.append({"page": page, "groups": []})
        elif group and pages:
            pages[-1]["groups"].append({"title": group, "options": []})
        elif k and pages and pages[-1]["groups"]:
            o = pages[-1]["groups"][-1]["options"]
            if k not in o:
                o.append(k)
    return [p for p in pages if any(g["options"] for g in p["groups"])]


def check(src: str, func: str, pages: list, options):
    """Fails when the tab names one of [options] (the schema's) that build() didn't put on a page: whatever helper adds
    it, the app would silently lose that setting."""
    found = {o for p in pages for g in p["groups"] for o in g["options"]}
    named = set(re.findall(r'"([A-Za-z][A-Za-z0-9_]*)(?:#\d+)?"', inlined(src, func)))
    missed = sorted((named & set(options)) - found - NOT_SHOWN)
    if missed:
        raise SystemExit(f"{func}: options added in a way layout.py doesn't read: {', '.join(missed)}")


if __name__ == "__main__":
    src = Path(sys.argv[1]).read_text(encoding="utf-8")
    out = {"process": build(src, "TabPrint"), "filament": build(src, "TabFilament")}
    options = json.loads(Path(__file__).resolve().parents[1].joinpath("schema.json").read_text())  # regenerate it first
    check(src, "TabPrint", out["process"], options)
    check(src, "TabFilament", out["filament"], options)
    Path(sys.argv[2]).write_text(json.dumps(out, indent=1))
    for k, v in out.items():
        print(k, [(p["page"], len(p["groups"]), sum(len(g["options"]) for g in p["groups"])) for p in v])
