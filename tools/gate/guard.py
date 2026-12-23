#!/usr/bin/env python3
"""Claude Code PreToolUse hook: stops the commands that would switch the merge gate off or go around it.

GitHub refuses ungated merges and releases by itself; what it can't refuse is the owner's account changing the rules.
This catches that slip on machines that have the hook (tools/gate/README.md). The maintainer does it in the browser.
"""
import json
import os
import re
import subprocess
import sys

REPO = "pandy-slicer-plugin"
WRITES = r"(-X|--method)[ =]?(?!GET\b)\w+|\s(-[fF]|--(field|raw-field|input)\b)"
PUSH = r"\bgit(\s+(-c\s+\S+|--?[\w-]+(=\S+)?))*\s+push\b"
SEPARATOR = r"&&|\|\||;|\n"
PATH = r"""((?:"[^"]*"|'[^']*'|\\.|\S)+)"""
QUOTED = r"""\"(?:\\.|[^"\\])*"|'[^']*'"""
RULES = (
    (lambda c: re.search(r"gh\s+api\b", c) and re.search(r"/(rulesets|branches/[^/\s]+/protection|actions/permissions)", c) and re.search(WRITES, c),
     "changing the repository's rules"),
    (lambda c: re.search(r"gh\s+workflow\s+disable|actions/workflows/[^/\s]+/disable", c), "disabling a workflow"),
    (lambda c: re.search(r"gh\s+pr\s+merge\b.*--admin", c), "merging past the rules"),
    (lambda c: re.search(r"gh\s+release\s+create\b", c), "making a release without release.py"),
    # gh reads any other value, in any case, as false or an error.
    (lambda c: re.search(r"gh\s+release\s+edit\b.*--draft=(?!(true|t|1)(\s|$))", c, re.I), "releasing without the Release workflow"),
    (lambda c: re.search(r"gh\s+api\b", c) and re.search(r"/(releases|git/refs|git/tags)\b", c) and re.search(WRITES, c), "releasing without the Release workflow"),
    (lambda c: re.search(PUSH + r".*[\s:+](refs/tags/)?v\d", c) or re.search(PUSH + r".*--(follow-)?tags", c), "pushing a release tag"),
    (lambda c: re.search(r"gh\s+pr\s+review\b.*\s(--approve|-a)\b", c) or re.search(r"gh\s+api\b.*(/reviews|graphql)\b", c) and re.search(r"\bAPPROVE\b", c),
     "giving the maintainer's approval"),
    (lambda c: re.search(r"gh\s+api\b", c) and re.search(r"/(reviews|issues/\d+(/labels)?)(\s|$)", c) and re.search(r"\s--input\b", c), "approving or labelling from a file, which can't be checked here,"),
    (lambda c: "maintainer-approved" in c and (re.search(r"gh\s+(pr|issue)\b.*(--add-label|\screate\b)", c) or
     re.search(r"gh\s+api\b", c) and re.search(WRITES, c) and not re.search(r"(-X|--method)[ =]?DELETE\b", c)), "giving the maintainer's approval"),
)


def is_ours(folder: str) -> bool:
    """A checkout can have any name; where it came from decides."""
    if not os.path.isdir(folder):
        return False
    origin = subprocess.run(["git", "-C", folder, "config", "--get", "remote.origin.url"], capture_output=True, text=True, timeout=10).stdout
    return REPO in origin


def plain(path: str) -> str:
    """As the shell would read it."""
    return os.path.expanduser(re.sub(r"""\\(.)|["']""", r"\1", path))


def main() -> int:
    event = json.load(sys.stdin)
    command = (event.get("tool_input") or {}).get("command") or ""
    command = command.replace("\\\n", " ")
    # Split as if quotes meant nothing, for commands inside them, and as the shell does, for options after a quoted text.
    unquoted = re.sub(QUOTED, lambda text: re.sub(SEPARATOR, " ", text[0]), command)
    return max(check(text, event.get("cwd") or os.getcwd()) for text in {command, unquoted})


def check(command: str, folder: str) -> int:
    for part in re.split(SEPARATOR, command):
        if moved := re.match(r"\s*cd\s+" + PATH, part):
            folder = os.path.join(folder, plain(moved.group(1)))
        elsewhere = re.search(r"\bgit\s+-C\s+" + PATH, part)
        where = os.path.join(folder, plain(elsewhere.group(1))) if elsewhere else folder
        part = re.sub(r"\bgit\s+-C\s+" + PATH, "git", part)
        for matches, what in RULES:
            # The repository may be named in the command or be where it runs.
            if matches(part.replace('"', "").replace("'", "")) and (REPO in command or not re.search(r"gccammelli/", part) and is_ours(where)):
                print(f"Stopped: {what} on {REPO} is the maintainer's to do. See tools/gate/README.md.", file=sys.stderr)
                return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, AttributeError, OSError, subprocess.SubprocessError) as e:
        print(f"The {REPO} guard couldn't read this command: {e}", file=sys.stderr)
        sys.exit(2)
