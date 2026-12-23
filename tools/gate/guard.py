#!/usr/bin/env python3
"""Claude Code PreToolUse hook: stops the commands that would switch the merge gate off or go around it.

GitHub refuses ungated merges and releases by itself; what it can't refuse is the owner's account changing the rules.
This catches that slip on machines that have the hook (tools/gate/README.md). The maintainer does it in the browser.
"""
import json
import os
import re
import shlex
import subprocess
import sys

REPO = "pandy-slicer-plugin"
LABEL = "maintainer-approved"
APPROVAL, RELEASE = "giving the maintainer's approval", "releasing without the Release workflow"
FIELDS = ("-f", "--raw-field", "-F", "--field", "--input")
# The options of `gh api` and git that are followed by a value; the first word that is neither is the endpoint or command.
API_VALUES = (*FIELDS, "-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template", "-p", "--preview", "--cache", "--hostname")
GIT_VALUES = ("-C", "-c", "--git-dir", "--work-tree", "--namespace")


def commands(text: str) -> list:
    """The simple commands in [text], each as the words the shell would make of it."""
    words = shlex.shlex(text.replace("\\\n", " "), posix=True, punctuation_chars=";&|()\n")
    words.whitespace, words.whitespace_split, words.commenters = " \t\r", True, ""
    try:
        words = list(words)
    except ValueError:  # an apostrophe in a here-document, say: then as if quotes meant nothing
        words = re.findall(r"[;&|()\n]+|[^\s;&|()\n]+", re.sub(r"[\"']", "", text))
    found = [[]]
    for word in words:
        if re.fullmatch(r"[;&|()\n]+", word):
            found.append([])
        else:
            found[-1].append(word)
    return [c for c in found if c]


def values(words: list, *names: str) -> list:
    """What the options [names] are given: "--name value", "--name=value", "-n value" or "-nvalue"."""
    found = []
    for i, word in enumerate(words):
        for name in names:
            if word == name:
                found += words[i + 1:i + 2]
            elif word.startswith(name + "="):
                found.append(word[len(name) + 1:])
            elif len(name) == 2 and word.startswith(name):
                found.append(word[2:])
    return found


def operands(words: list, valued: tuple) -> list:
    """The words that are neither options nor their values."""
    return [w for i, w in enumerate(words) if not w.startswith("-") and not (i and words[i - 1] in valued)]


def api(words: list):
    endpoint, fields = (operands(words, API_VALUES) or [""])[0], values(words, *FIELDS)
    method = ([m.upper() for m in values(words, "-X", "--method")] or ["POST" if fields else "GET"])[-1]
    said, unseen = " ".join([endpoint, *fields]), values(words, "--input")
    if method == "GET" or endpoint.endswith("/comments") or endpoint.strip("/") == "graphql" and not unseen and "mutation" not in said:
        return None
    if re.search(r"/(rulesets|branches/[^/]+/protection|actions/permissions)", endpoint):
        return "changing the repository's rules"
    if re.search(r"/actions/workflows/[^/]+/disable", endpoint):
        return "disabling a workflow"
    if re.search(r"/(releases|git/refs|git/tags)\b", endpoint):
        return RELEASE
    if re.search(r"/reviews\b|^/?graphql$", endpoint) and re.search(r"\bAPPROVE\b", said) or LABEL in said and method != "DELETE":
        return APPROVAL
    if unseen and re.search(r"/reviews\b|^/?graphql$|/issues/\d+(/labels)?$", endpoint):
        return "approving or labelling from a file, which can't be checked here,"
    return None


def gh(words: list):
    kind, action = (operands(words, ("-R", "--repo")) + ["", ""])[:2]
    if kind == "api":
        return api(words[words.index("api") + 1:])
    if (kind, action) == ("workflow", "disable"):
        return "disabling a workflow"
    if (kind, action) == ("pr", "merge") and "--admin" in words:
        return "merging past the rules"
    if (kind, action) == ("release", "create"):
        return "making a release without release.py"
    # gh reads any other value, in any case, as false or an error.
    if (kind, action) == ("release", "edit") and any(re.fullmatch(r"--draft=(?!(true|t|1)$).*", w, re.I) for w in words):
        return RELEASE
    if (kind, action) == ("pr", "review") and any(w == "--approve" or re.match(r"-a", w) for w in words):
        return APPROVAL
    if kind in ("pr", "issue") and any(LABEL in v for v in values(words, "--add-label", *(("--label", "-l") if action == "create" else ()))):
        return APPROVAL
    return None


def git(words: list):
    command = operands(words, GIT_VALUES)
    if command[:1] == ["push"] and (any(re.match(r"\+?([^:]*:)?(refs/tags/)?v\d", w) for w in command[1:]) or {"--tags", "--follow-tags"} & set(words)):
        return "pushing a release tag"
    return None


def is_ours(folder: str) -> bool:
    """A checkout can have any name; where it came from decides."""
    if not os.path.isdir(folder):
        return False
    origin = subprocess.run(["git", "-C", folder, "config", "--get", "remote.origin.url"], capture_output=True, text=True, timeout=10).stdout
    return REPO in origin


def problem(text: str, folder: str, named: bool, depth: int = 0):
    """What [text], run in [folder], would do that is the maintainer's to do. [named]: the command names the repository."""
    for words in commands(text):
        if words[0] in ("cd", "pushd") and len(words) > 1:
            folder = os.path.join(folder, os.path.expanduser(words[1]))
        at = next((i for i, w in enumerate(words) if re.fullmatch(r"[$`{]*(\S*/)?(gh|git)", w)), None)
        if at is not None:
            rest, is_git = words[at + 1:], words[at].endswith("git")
            where = os.path.join(folder, *map(os.path.expanduser, values(rest, "-C"))) if is_git else folder
            what = git(rest) if is_git else gh(rest)
            # The repository may be named in the command or be where it runs.
            if what and (named or not any("gccammelli/" in w for w in rest) and is_ours(where)):
                return what
        # A command inside a quoted text: what another program is given to run, or $(…) in any text.
        inner = [w for w in (words if at is None else words[:at]) if re.search(r"\s", w)] + [t for w in words for t in re.findall(r"\$\(([^)]*)|`([^`]*)", w) for t in t if t]
        for w in inner:
            if depth < 4 and (what := problem(w, folder, named, depth + 1)):
                return what
    return None


def main() -> int:
    event = json.load(sys.stdin)
    command = (event.get("tool_input") or {}).get("command") or ""
    if what := problem(command, event.get("cwd") or os.getcwd(), REPO in command):
        print(f"Stopped: {what} on {REPO} is the maintainer's to do. See tools/gate/README.md.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, AttributeError, OSError, subprocess.SubprocessError) as e:
        print(f"The {REPO} guard couldn't read this command: {e}", file=sys.stderr)
        sys.exit(2)
