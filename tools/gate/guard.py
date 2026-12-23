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
PUSH = r"\bgit(\s+(-[cC]\s+\S+|--?[\w-]+(=\S+)?))*\s+push\b"
TRUE = r"--draft(=(true|t|1))?(\s|$)"  # gh reads any other value, in any case, as false or an error
SEPARATOR = r"&&|\|\||;|\n"
QUOTED = r"""\"(?:\\.|[^"\\])*"|'[^']*'"""
RULES = (
    (lambda c: re.search(r"gh\s+api\b", c) and re.search(r"/(rulesets|branches/[^/\s]+/protection|actions/permissions)", c) and re.search(WRITES, c),
     "changing the repository's rules"),
    (lambda c: re.search(r"gh\s+workflow\s+disable|actions/workflows/[^/\s]+/disable", c), "disabling a workflow"),
    (lambda c: re.search(r"gh\s+pr\s+merge\b.*--admin", c), "merging past the rules"),
    (lambda c: re.search(r"gh\s+release\s+create\b", c) and not re.search(TRUE, c, re.I), "releasing without the Release workflow"),
    (lambda c: re.search(r"gh\s+release\s+edit\b.*--draft=", c) and not re.search(TRUE, c, re.I), "releasing without the Release workflow"),
    (lambda c: re.search(r"gh\s+api\b", c) and re.search(r"/(releases|git/refs|git/tags)\b", c) and re.search(WRITES, c), "releasing without the Release workflow"),
    (lambda c: re.search(PUSH + r".*[\s:+](refs/tags/)?v\d", c) or re.search(PUSH + r".*--(follow-)?tags", c), "pushing a release tag"),
    (lambda c: re.search(r"gh\s+pr\s+review\b.*\s(--approve|-a)\b", c) or re.search(r"gh\s+api\b.*/reviews\b", c) and re.search(r"\bAPPROVE\b", c),
     "giving the maintainer's approval"),
    (lambda c: "maintainer-approved" in c and re.search(r"gh\s+(pr|issue|api)\b", c) and
     ("--add-label" in c or not re.search(r"--remove-label|(-X|--method)[ =]?DELETE\b", c)), "giving the maintainer's approval"),
)


def is_ours(folder: str) -> bool:
    """A checkout can have any name; where it came from decides."""
    if not os.path.isdir(folder):
        return False
    origin = subprocess.run(["git", "-C", folder, "config", "--get", "remote.origin.url"], capture_output=True, text=True, timeout=10).stdout
    return REPO in origin


def main() -> int:
    event = json.load(sys.stdin)
    command = (event.get("tool_input") or {}).get("command") or ""
    command = command.replace("\\\n", " ")
    # Split as if quotes meant nothing, for commands inside them, and as the shell does, for options after a quoted text.
    unquoted = re.sub(QUOTED, lambda text: re.sub(SEPARATOR, " ", text[0]), command)
    return max(check(text, event.get("cwd") or os.getcwd()) for text in {command, unquoted})


def check(command: str, folder: str) -> int:
    for part in re.split(SEPARATOR, command):
        if moved := re.match(r"\s*cd\s+(\S+)", part):
            folder = os.path.join(folder, os.path.expanduser(moved.group(1).strip("'\"")))
        elsewhere = re.search(r"\bgit\s+-C\s+(\S+)", part)
        where = os.path.join(folder, os.path.expanduser(elsewhere.group(1).strip("'\""))) if elsewhere else folder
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
