#!/usr/bin/env python3
"""Claude Code PreToolUse hook: stops the commands that would switch the merge gate off or go around it.

It catches slips early, on machines that have it (tools/gate/README.md), and rather stops too much: a command counts as
being about this repository unless it says otherwise. What enforces the rules is GitHub. The maintainer does these in the browser.
"""
import json
import os
import re
import shlex
import subprocess
import sys

REPO = "pandy-slicer-plugin"
LABEL = "maintainer-approved"
APPROVAL, RELEASE, RULES = "giving the maintainer's approval", "releasing without the Release workflow", "changing the repository's settings"
UNSEEN = "sending a file that this hook can't read, where it could approve or label,"
FIELDS = ("-f", "--raw-field", "-F", "--field", "--input")
# The options of `gh api` and git that are followed by a value; the first word that is neither is the endpoint or command.
API_VALUES = (*FIELDS, "-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template", "-p", "--preview", "--cache", "--hostname")
GIT_VALUES = ("-C", "-c", "--git-dir", "--work-tree", "--namespace")
# What follows these in other gh commands is text, whatever it looks like.
TEXT = ("-b", "--body", "-t", "--title", "--subject", "-n", "--notes", "-F", "--body-file", "--notes-file")
HELP = (f"If it is about another repository, name that one with -R OWNER/NAME or in the API path, or run it from a folder outside {REPO}, "
        "with every folder written out. A branch named like a version can be pushed as refs/heads/NAME. See tools/gate/README.md.")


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


def options(words: list, valued: tuple = TEXT) -> list:
    """[words] without what is given to the options in [valued]. Texts given to --body and the like decide nothing, also
    when one is itself the name of an option."""
    found, given = [], False
    for word in words:
        if not given:
            found.append(word)
        given = not given and word in valued
    return found


def operands(words: list, valued: tuple) -> list:
    """The words that are neither options nor their values."""
    return [w for w in options(words, valued) if not w.startswith("-")]


def endpoint_of(words: list) -> str:
    """What `gh api` is asked for, without the parts that may be left out."""
    return (operands(words, API_VALUES) or [""])[0].removeprefix("https://api.github.com").strip("/")


def api(words: list):
    endpoint, fields = endpoint_of(words), values(words, *FIELDS)
    method = ([m.upper() for m in values(words, "-X", "--method")] or ["POST" if fields else "GET"])[-1]
    graphql = endpoint == "graphql"
    # A typed field's value can come from a file as well: -F query=@file, or @- for standard input. In REST a body is only text.
    said, unseen = " ".join([endpoint, *fields]), values(words, "--input") + [f for f in values(words, "-F", "--field") if "=@" in f and (graphql or not f.startswith("body="))]
    if method == "GET" or re.search(r"/comments(/\d+)?$", endpoint) or graphql and not unseen and "mutation" not in said:
        return None
    if re.search(r"/(rulesets|branches/[^/]+/protection|environments|keys|actions/(permissions|secrets|variables))\b", endpoint) or re.fullmatch(r"repos/[^/]+/[^/]+", endpoint):
        return RULES
    if re.search(r"/actions/workflows/[^/]+/disable", endpoint):
        return "disabling a workflow"
    if re.search(r"/(releases|git/refs|git/tags)\b", endpoint):
        return RELEASE
    if graphql and re.search(r"(create|update|delete)\w*(Ruleset|Protection|Environment|Refs?\b)", said):
        return RULES
    if graphql and re.search(r"(add|create|update)Label", said) or (graphql or re.search(r"/reviews\b", endpoint)) and re.search(r"\bAPPROVE\b", said) or LABEL in said and method != "DELETE":
        return APPROVAL
    if unseen and (graphql or re.search(r"/reviews\b|/issues/\d+(/labels)?$", endpoint)):
        return UNSEEN
    return None


def gh(words: list):
    kind, action, third = (operands(words, ("-R", "--repo")) + ["", "", ""])[:3]
    if kind == "api":
        return api(words[words.index("api") + 1:])
    if (kind, action) == ("workflow", "disable"):
        return "disabling a workflow"
    if kind in ("secret", "variable") and action in ("set", "delete", "remove") or kind == "repo" and action in ("edit", "delete", "archive", "rename", "deploy-key") and third != "list":
        return RULES
    if (kind, action) == ("pr", "merge") and any(w.startswith("--admin") for w in words):
        return "merging past the rules"
    if kind == "release" and action in ("create", "new", "upload", "delete-asset"):
        return "making a release without release.py"
    # A draft that is out of date may go; a tag may not.
    if kind == "release" and any(re.match(r"--(cleanup-)?tag\b", w) for w in options(words)):
        return "changing a release tag"
    # gh reads any other value, in any case, as false or an error.
    if (kind, action) == ("release", "edit") and any(re.fullmatch(r"--draft=(?!(true|t|1)$).*", w, re.I) for w in words):
        return RELEASE
    if (kind, action) == ("pr", "review") and any(re.match(r"--approve|-a", w) for w in options(words)):
        return APPROVAL
    if kind in ("pr", "issue") and any(LABEL in v for v in (options(words) if action in ("create", "new") else values(words, "--add-label"))):
        return APPROVAL
    return None


def git(words: list):
    command = operands(words, GIT_VALUES)
    # What a refspec writes to is after its colon.
    if command[:1] == ["push"] and (any(re.match(r"\+?((refs/)?tags/|refs/\*|v\d)", w.split(":")[-1]) for w in command[1:])
                                    or {"--tags", "--follow-tags", "--mirror"} & set(words) or any("push.followtags" in w.lower() for w in words)):
        return "pushing a release tag"
    return None


def nested(words: list) -> list:
    """The commands inside a word: a quoted text that another program may be given to run, or $(…) in any text."""
    return [w for w in words if re.search(r"\s", w)] + [t for w in words for found in re.findall(r"\$\(([^)]*)|`([^`]*)", w) for t in found if t]


def folders(text: str, start: str, depth: int = 0) -> list:
    """Where the commands in [text] may run: every folder it changes to or gives git, without following which holds when."""
    found = [start]
    for words in commands(text):
        for i, word in enumerate(words):
            if word in ("cd", "pushd"):
                to = next((w for w in words[i + 1:] if not w.startswith("-")), "")
                found += [os.path.join(at, os.path.expanduser(to)) for at in dict.fromkeys((start, found[-1]))]
        for to in values(words, "-C", "--git-dir", "--work-tree"):
            found.append(os.path.join(found[-1], os.path.expanduser(to)))
        if depth < 4:
            found += [f for inner in nested(words) for f in folders(inner, found[-1], depth + 1)[1:]]
    return found


def is_ours(folder: str) -> bool:
    """A checkout can have any name; where it came from decides. A folder only the shell can work out might be it."""
    if re.search(r"[$`]", folder):
        return True
    if not os.path.isdir(folder):
        return False
    origin = subprocess.run(["git", "-C", folder, "config", "--get", "remote.origin.url"], capture_output=True, text=True, timeout=10).stdout
    return REPO in origin.lower()


def names_another(words: list) -> bool:
    """Whether this gh command says itself, where gh reads it, that it is about another repository."""
    if (operands(words, ("-R", "--repo")) or [""])[0] == "api":
        named = re.findall(r"^repos/([^/]+/[^/]+)", endpoint_of(words[words.index("api") + 1:]))
    else:
        named = values([w for w in options(words) if not re.search(r"\s", w)], "-R", "--repo")
    return bool(named) and all(re.fullmatch(r"[\w./:-]*[\w.-]+/[\w.-]+", n) and REPO not in n.lower() for n in named)


def problem(text: str, ours, depth: int = 0):
    """What [text] would do that is the maintainer's to do. [ours]: tells whether it may be about this repository."""
    for words in commands(text):
        at = next((i for i, w in enumerate(words) if re.fullmatch(r"[$`{]*(\S*/)?(gh|git)", w)), None)
        if at is not None:
            rest = words[at + 1:]
            what = git(rest) if words[at].endswith("git") else None if names_another(rest) else gh(rest)
            if what and ours():
                return what
        for inner in nested(words if at is None else words[:at]) + [n for w in words[at or 0:] for n in nested([w]) if n != w]:
            if depth < 4 and (what := problem(inner, ours, depth + 1)):
                return what
    return None


def main() -> int:
    event = json.load(sys.stdin)
    command = (event.get("tool_input") or {}).get("command") or ""
    if what := problem(command, lambda: REPO in command.lower() or any(map(is_ours, folders(command, event.get("cwd") or os.getcwd())))):
        print(f"Stopped: {what} on {REPO} is the maintainer's to do. {HELP}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, AttributeError, OSError, subprocess.SubprocessError) as e:
        print(f"The {REPO} guard couldn't read this command: {e}", file=sys.stderr)
        sys.exit(2)
