#!/usr/bin/env python3
"""Decides whether a pull request may merge, from evidence on GitHub alone. Anything missing or unreadable refuses.

  gate.py PR_NUMBER    run by .github/workflows/merge-gate.yml from main, never from the pull request's own copy

The rules are in tools/gate/README.md. Evidence records are pull request comments by the maintainer's account that
tools/gate/evidence.py writes; each names the commit it was made on and a digest of everything that goes into the app.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tokenize
import zipfile
from fnmatch import fnmatch

MAINTAINER = "gccammelli"
MARKER = "<!-- pandy-evidence:v1 -->"
STATUS = "merge-gate"
APPROVED = "maintainer-approved-"  # and what of: see approval_label()
VERSION_FILE = "app/build.gradle.kts"
ENGINE_KIND = "shared/src/commonMain/kotlin/io/github/gccammelli/pandystudio/slicer/EngineKind.kt"
# Nothing here reaches the APK. Every path that isn't listed counts as part of the app.
NOT_IN_APP = ("docs/*", "*.md", "LICENSE", ".gitignore", ".coderabbit.yaml", ".github/*", "tools/gate/*")
ENGINES = {"bambu": "BAMBU", "orca": "ORCA"}
# What each engine must have done on a phone: (check, case).
PHONE_CHECKS = {
    "bambu": {("slice", "cube"), ("slice", "benchy")},
    "orca": {("slice", "cube"), ("slice", "benchy"), ("resources", "cube"), ("stale-resources", "cube"),
             ("server-refusal", "cube"), ("unknown-engine", "cube")},
}
MIN_REVIEW_MODELS = 2
# The whole suite, not its quick subset: smoke.py --all for Orca, the smoke suite for Bambu Studio.
MIN_PARITY_CASES = {"bambu": 37, "orca": 22}
# Bambu Studio's output varies, so it is compared this many times, each with this many official runs.
BAMBU_RUNS, BAMBU_REF_RUNS = 10, 20
# With floating-shell detection off it repeats itself exactly, and then so must the engine, every time.
STABLE_RUNS, MIN_STABLE_CASES = 5, 36
# The cases that don't repeat even so (cases.varying()): the phone build is compared on them with the default settings.
MIN_ARM_DEFAULT_CASES = 1
# The engines as the APK carries them. The build for phones can round differently from the one for PCs, so it is compared too.
LIBRARIES = {"bambu": "lib/arm64-v8a/libpandy_engine.so", "orca": "lib/arm64-v8a/libpandy_orca.so"}
MIN_ARM_CASES = {"bambu": MIN_STABLE_CASES, "orca": MIN_PARITY_CASES["orca"]}
CATALOG = "tools/gate/catalog.json"
# Cases that differ from the official build for a reason, reviewed with the change that adds them.
KNOWN_DIFFERENCES = "tools/gate/known-differences.json"
# The code that decides what is in a record: one made by another version of it doesn't count.
MAKERS = {"parity": ("tools/gate/comparing.py",), "phone": ("tools/gate/comparing.py", "tools/gate/on_phone.py")}


class Refused(Exception):
    """The evidence can't be read, so nothing is allowed."""


# ---- the commit

def git(*args) -> bytes:
    run = subprocess.run(["git", *args], capture_output=True)
    if run.returncode:
        raise Refused(f"git {args[0]} failed: {run.stderr.decode(errors='replace').strip()}")
    return run.stdout


def in_app(path: str) -> bool:
    return not any(fnmatch(path, p) for p in NOT_IN_APP)


def without_version(text: str) -> str:
    text = re.sub(r"(?m)^(\s*versionCode = )\d+$", r"\g<1>0", text)
    return re.sub(r'(?m)^(\s*versionName = )"[0-9.]+"$', r'\g<1>"0"', text)


def tree(commit: str) -> dict:
    """path -> "mode blob" for every file of [commit]."""
    files = {}
    for entry in git("ls-tree", "-r", "-z", commit).decode().split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            mode, _, blob = meta.split(" ")
            files[path] = f"{mode} {blob}"
    return files


def show(commit: str, path: str) -> str:
    return git("show", f"{commit}:{path}").decode()


def app_files(commit: str) -> dict:
    """The files that decide what the app does, the version number apart: a bump alone needs no new phone test."""
    files = {p: v for p, v in tree(commit).items() if in_app(p)}
    files[VERSION_FILE] = hashlib.sha256(without_version(show(commit, VERSION_FILE)).encode()).hexdigest()
    return files


def digest(files: dict) -> str:
    return hashlib.sha256("\n".join(f"{p}\0{v}" for p, v in sorted(files.items())).encode()).hexdigest()


def app_digest(commit: str) -> str:
    return digest(app_files(commit))


def compared(path: str) -> set:
    """The engines whose comparison with the official build a file is part of; the rest can change without repeating those hours."""
    if path.startswith("engine/orca/"):
        return {"orca"}
    if path.startswith(("engine/", "third_party/", "equivalence/pandy_equiv/")):  # shared start-up code and maths library, and the comparing itself
        return set(ENGINES)
    if path.startswith("equivalence/") and (path.endswith(".json") or path == "equivalence/run.py"):
        return {"bambu"}
    return set()


def words(source: str) -> list:
    """What a Python file says, without comments, docstrings and layout. The same in every version of Python from 3.11 on:
    some split an f-string into parts and some don't, so it is taken as it is written."""
    lines, found, starts = source.splitlines(keepends=True), [], []
    for t in tokenize.generate_tokens(io.StringIO(source).readline):
        name = tokenize.tok_name[t.type]
        if name.endswith("STRING_START"):
            starts.append(t.start)
        elif name.endswith("STRING_END"):
            (row, column), (last, end) = starts.pop(), t.end
            if not starts:
                found.append("".join([*lines[row - 1:last - 1], lines[last - 1][:end]])[column:])
        elif name in ("NEWLINE", "INDENT", "DEDENT"):
            # A text that is a statement of its own does nothing.
            if name == "NEWLINE" and found and found[-1][:1] in "\"'" and (len(found) == 1 or found[-2] in ("NEWLINE", "INDENT", "DEDENT")):
                found.pop()
            else:
                found.append(name)
        elif not starts and name not in ("COMMENT", "NL", "ENDMARKER"):
            found.append(t.string)
    return found


def maker(kind: str, read) -> str:
    """The hash of the code that makes records of this [kind]; [read] gives a file's text."""
    return hashlib.sha256(json.dumps([words(read(path)) for path in MAKERS[kind]]).encode()).hexdigest()


def engine_digest(commit: str, engine: str) -> str:
    return digest({p: v for p, v in app_files(commit).items() if engine in compared(p)})


def engine_versions(commit: str) -> dict:
    text = show(commit, ENGINE_KIND)
    found = {}
    for engine, name in ENGINES.items():
        match = re.search(rf'\b{name}\("{engine}", "[^"]+", "([0-9.]+)"', text)
        if not match:
            raise Refused(f"No version for the {engine} engine in {ENGINE_KIND}")
        found[engine] = match.group(1)
    return found


def catalog(commit: str) -> dict:
    """The printers and settings the app offers per engine, as the last phone-tested build had them."""
    if CATALOG not in tree(commit):
        return {}
    listed = json.loads(show(commit, CATALOG))
    if listed.keys() != ENGINES.keys() or not all(listed.values()):
        raise Refused(f"{CATALOG} must list both engines")
    return listed


def catalog_digest(names: list) -> str:
    return hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest()


def removed_names(base: str, head: str) -> list:
    before, after = catalog(base), catalog(head)
    return [f"{engine} {name}" for engine in before for name in sorted(set(before[engine]) - set(after.get(engine, [])))]


def approval_label(removed: list) -> str:
    """Names what may go, so that it says nothing about what a later push removes."""
    return APPROVED + catalog_digest(removed)[:8]


def known_differences(commit: str, engine: str, version: str) -> dict:
    if KNOWN_DIFFERENCES not in tree(commit):
        return {}
    listed = json.loads(show(commit, KNOWN_DIFFERENCES)).get(f"{engine} {version}", {})
    if not all(isinstance(reason, str) and len(reason) >= 20 for reason in listed.values()):
        raise Refused(f"{KNOWN_DIFFERENCES}: every known difference needs a reason")
    return listed


def requirements(base: str, head: str) -> dict:
    """What a change from [base] to [head] has to prove."""
    before, after = tree(base), tree(head)
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    old, new = app_files(base), app_files(head)
    app = {p for p in old.keys() | new.keys() if old.get(p) != new.get(p)}
    was, now = engine_versions(base), engine_versions(head)
    parity = {e for e in ENGINES if was[e] != now[e]}.union(*map(compared, app))
    return {"reviews": changed != {VERSION_FILE} or bool(app), "phone": sorted(ENGINES) if app or CATALOG in changed else [], "parity": sorted(parity),
            "removed": removed_names(base, head), "known": {e: known_differences(head, e, now[e]) for e in sorted(parity)},
            "catalog": {e: catalog_digest(names) for e, names in catalog(head).items()},
            "made_by": {kind: maker(kind, lambda path: show(head, path)) if after.keys() >= set(paths) else None for kind, paths in MAKERS.items()}}


# ---- the evidence

def records(comments: list) -> list:
    """The evidence in [comments], oldest first. A damaged record is an error, not a missing one."""
    found = []
    for comment in sorted(comments, key=lambda c: (c["created_at"], c["id"])):
        body = comment["body"] or ""
        if MARKER not in body or comment["user"]["login"] != MAINTAINER:
            continue
        blocks = re.findall(r"```json\n(.*?)\n```", body, re.S)
        try:
            # Two would leave open which one counts: text quoted in a comment must never pass for its record.
            (block,) = blocks
            record = json.loads(block)
            if not isinstance(record, dict) or not all(isinstance(record[k], str) for k in ("kind", "commit", "app")):
                raise ValueError
        except (KeyError, ValueError):
            raise Refused(f"Evidence comment {comment['id']} is damaged; fix or delete it")
        found.append(record)
    return found


def latest(found: list, kind: str, key: str) -> dict:
    return {r.get(key): r for r in found if r["kind"] == kind}


def phone_problems(record, engine: str, version: str, catalog_sha256) -> list:
    if not record:
        return [f"no phone test of the {engine} engine for this version of the app"]
    problems = []
    if record.get("engine_version") != version:
        problems.append(f"the phone sliced with {engine} {record.get('engine_version')}, not {version}")
    if not record.get("apk_files"):
        problems.append(f"the {engine} phone test doesn't say which engine files it used")
    if not catalog_sha256 or record.get("catalog_sha256") != catalog_sha256:
        problems.append(f"{CATALOG} doesn't match the printers and settings {engine} has in the tested app")
    runs = {(r.get("check"), r.get("case")): r for r in record.get("runs") or []}
    for check, case in sorted(PHONE_CHECKS[engine]):
        run = runs.get((check, case))
        if not run:
            problems.append(f"the phone test of {engine} lacks {check} {case}")
        elif run.get("passed") is not True:
            problems.append(f"{check} {case} failed on the phone with {engine}")
        elif check == "slice" and not (run.get("md5_verified") is True and run.get("safety_problems") == []
                                       and (engine != "orca" or run.get("identical") is True)):
            problems.append(f"{case} sliced on the phone with {engine} isn't verified")
    return problems


def apk_files(path) -> dict:
    """SHA-256 of the engines and their resources in an APK: the same in a test build and in the release."""
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith(("lib/", "assets/")) and not n.startswith("assets/dexopt/") and not n.endswith("/")]
        return {n: hashlib.sha256(z.read(n)).hexdigest() for n in sorted(names)}


def apk_catalog(path) -> dict:
    """The printers and settings an APK offers, from the archives its engines ship with."""
    archives = {"bambu": ("assets/engine-resources.zip", "resources/profiles/BBL.json"),
                "orca": ("assets/orca-resources.zip", "pandy/editor/profiles/BBL.json")}
    found = {}
    with zipfile.ZipFile(path) as apk:
        for engine, (archive, profiles) in archives.items():
            with zipfile.ZipFile(io.BytesIO(apk.read(archive))) as z:
                index, layout = json.loads(z.read(profiles)), json.loads(z.read("pandy/layout.json"))
                # The list also names base presets and G-code templates, which nobody can choose.
                folder = profiles.removesuffix(".json")
                printers = {f"printer {p['name']}" for p in index["machine_list"]
                            if json.loads(z.read(f"{folder}/{p['sub_path']}")).get("instantiation") == "true"}
            settings = {f"{kind} setting {key}" for kind in ("process", "filament") for page in layout[kind] for group in page["groups"] for key in group["options"]}
            if not printers or not settings:
                raise Refused(f"The {engine} engine's archive lists no printers or settings")
            found[engine] = sorted(printers | settings)
    return found


def parity_problems(record, engine: str, version: str, known: dict) -> list:
    if not record:
        return [f"no comparison of {engine} with the official build for this version of the app"]
    problems = []
    if record.get("engine_version") != version:
        problems.append(f"the comparison is of {engine} {record.get('engine_version')}, not {version}")
    cases = record.get("cases")
    if not cases or not isinstance(cases, dict):
        return problems + [f"the comparison of {engine} lists no cases"]
    if len(cases) < MIN_PARITY_CASES[engine]:
        problems.append(f"the comparison of {engine} covers {len(cases)} of {MIN_PARITY_CASES[engine]} cases")
    if engine == "bambu" and not (record.get("runs", 0) >= BAMBU_RUNS and record.get("ref_runs", 0) >= BAMBU_REF_RUNS):
        problems.append(f"bambu needs {BAMBU_RUNS} runs, each compared with {BAMBU_REF_RUNS} official ones")
    if engine == "bambu":
        stable = record.get("stable") or {}
        if record.get("stable_runs", 0) < STABLE_RUNS or len(stable) < MIN_STABLE_CASES:
            problems.append(f"bambu needs {STABLE_RUNS} runs of the smoke-stable suite")
        problems += [f"bambu differs from the official build with floating-shell detection off: {name}" for name, result in sorted(stable.items()) if result != "same"]
    arm = record.get("arm") or {}
    if len(arm) < MIN_ARM_CASES[engine] or not record.get("arm_sha256"):
        problems.append(f"the phone build of {engine} was compared on {len(arm)} of {MIN_ARM_CASES[engine]} cases")
    if engine == "bambu" and record.get("arm_runs", 0) < STABLE_RUNS:
        problems.append(f"the phone build of bambu needs {STABLE_RUNS} runs of the smoke-stable suite")
    if engine == "bambu":
        varying = record.get("arm_default") or {}
        if record.get("arm_default_runs", 0) < BAMBU_RUNS or len(varying) < MIN_ARM_DEFAULT_CASES:
            problems.append(f"the phone build of bambu needs {BAMBU_RUNS} runs with the default settings of what smoke-stable leaves out")
        problems += [f"the phone build of bambu differs from the official build with the default settings: {name}" for name, result in sorted(varying.items()) if result != "same"]
    problems += [f"the phone build of {engine} differs from the official build: {name}" for name, result in sorted(arm.items()) if result != "same"]
    if engine == "orca" and record.get("eigen") is not True:
        problems.append("the eigen-parity test of orca's maths library hasn't passed")
    return problems + [f"{engine} differs from the official build: {name}" for name, result in sorted(cases.items())
                       if not (result == "same" or result == "differs" and name in known)]


def outdated(record, need: dict) -> list:
    """Not asked at a release: a record that counted when its change was merged still does, whatever the tools do by now."""
    if record and (not record.get("made_by") or record["made_by"] != need["made_by"][record["kind"]]):
        return [f"the {record['kind']} record of {record['engine']} was made by another version of {' or '.join(MAKERS[record['kind']])}"]
    return []


def other_binary(phone, parity, engine: str) -> list:
    """The engine that was compared must be the one in the app."""
    if phone and parity and (phone.get("apk_files") or {}).get(LIBRARIES[engine]) != parity.get("arm_sha256"):
        return [f"the {engine} engine in the tested app isn't the one that was compared with the official build"]
    return []


def same_model(name) -> str:
    """One model can be offered by several providers, and free as well."""
    return str(name or "").split("/")[-1].removesuffix("-free")


def failed_reviews(found: list, head: str, model: str) -> list:
    return [r for r in found if r["kind"] == "review" and r["commit"] == head and same_model(r.get("model")) == model and r.get("passed") is not True]


def review_problems(found: list, head: str) -> list:
    reviews = latest([{**r, "model": same_model(r.get("model"))} for r in found if r["commit"] == head], "review", "model")
    problems = [f"the review by {m} found problems that are still open" for m, r in sorted(reviews.items(), key=str) if r.get("passed") is not True]
    # Asking again until the answer is a pass proves nothing: it must have judged its own earlier findings.
    problems += [f"the review by {m} passed without judging its earlier findings on this commit" for m, r in sorted(reviews.items(), key=str)
                 if r.get("passed") is True and not {f.get("transcript_sha256") for f in failed_reviews(found, head, m)} <= set(r.get("judged") or [])]
    passed = [m for m, r in reviews.items() if m and r.get("passed") is True and r.get("transcript_sha256")]
    if len(passed) < MIN_REVIEW_MODELS:
        problems.append(f"{len(passed)} of {MIN_REVIEW_MODELS} reviews by different models passed on this exact commit")
    return problems


def coderabbit_problems(checks: list, comments: list, reviews: list, head: str) -> list:
    """Its check also turns green when a review was skipped or rate-limited, so look for the review itself."""
    runs = [c for c in checks if c["name"] == "CodeRabbit" and c["app"]["slug"] == "coderabbitai" and c["head_sha"] == head]
    run = max(runs, key=lambda c: c["started_at"] or "", default=None)
    if not run or run["status"] != "completed":
        return ["CodeRabbit hasn't finished reviewing this commit"]
    if run["conclusion"] != "success" or "Review completed" not in ((run.get("output") or {}).get("summary") or ""):
        return ["CodeRabbit didn't complete a review of this commit"]
    covered = any(r["user"]["login"] == "coderabbitai[bot]" and r["commit_id"] == head for r in reviews)
    for comment in comments:
        if comment["user"]["login"] == "coderabbitai[bot]":
            for text in re.findall(r"<!-- final_review_risk_coverage:(\{.*?\}) -->", comment["body"] or ""):
                try:
                    coverage = json.loads(text)
                except ValueError:
                    continue
                covered |= coverage.get("coveredCommitId") == head and coverage.get("kind") == "reviewed"
    return [] if covered else ["CodeRabbit doesn't say it reviewed this exact commit"]


def ours(pr: dict) -> bool:
    return pr["user"]["login"] == MAINTAINER and (pr["head"]["repo"] or {}).get("full_name") == pr["base"]["repo"]["full_name"]


def approved(reviews: list, head: str) -> bool:
    """Whether the maintainer approved exactly this commit. A label would still be there after the next push."""
    own = [r for r in reviews if r["user"]["login"] == MAINTAINER and r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")]
    return bool(own) and own[-1]["state"] == "APPROVED" and own[-1]["commit_id"] == head


def judge(pr: dict, need: dict, versions: dict, app: str, engines: dict, comments: list, checks: list, reviews: list) -> list:
    """Every reason not to merge; empty means it may."""
    head, problems = pr["head"]["sha"], []
    labels = {label["name"] for label in pr["labels"]}
    if not ours(pr) and not approved(reviews, head):
        problems.append("it comes from someone else and needs the maintainer's approving review of this exact commit")
    if pr["draft"]:
        problems.append("it is a draft")
    found = records(comments)
    current = [r for r in found if r["app"] == app]
    if need["reviews"]:
        problems += coderabbit_problems(checks, comments, reviews, head) + review_problems(found, head)
    phones = latest(current, "phone", "engine")
    for engine in need["phone"]:
        problems += phone_problems(phones.get(engine), engine, versions[engine], need["catalog"].get(engine)) + outdated(phones.get(engine), need)
    if need["phone"] and len({json.dumps(phones[e].get("apk_files"), sort_keys=True) for e in need["phone"] if e in phones}) > 1:
        problems.append("the engines weren't tested in the same app build")
    for engine in need["parity"]:
        same = [r for r in found if r.get("engine_inputs") == engines[engine]]
        record = latest(same, "parity", "engine").get(engine)
        problems += parity_problems(record, engine, versions[engine], need["known"].get(engine, {})) + other_binary(phones.get(engine), record, engine) + outdated(record, need)
    if need["removed"] and approval_label(need["removed"]) not in labels:
        problems.append(f"it removes printers or settings, which needs the maintainer's label {approval_label(need['removed'])}: {', '.join(need['removed'])}")
    return problems


# ---- GitHub

def api(path: str, *args):
    run = subprocess.run(["gh", "api", path, *args], capture_output=True, text=True)
    if run.returncode:
        raise Refused(f"GitHub didn't answer {path.split('?')[0]}: {run.stderr.strip()[:200]}")
    return json.loads(run.stdout) if run.stdout.strip() else None


def pages(path: str, key=None) -> list:
    out, page = [], 1
    while True:
        data = api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        batch = data[key] if key else data
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def evaluate(repo: str, number: int) -> tuple:
    pr = api(f"repos/{repo}/pulls/{number}")
    head = pr["head"]["sha"]
    for other in pages(f"repos/{repo}/pulls?state=open&base=main"):
        if other["head"]["sha"] == head and other["number"] != number:  # their labels and reviews differ, but the verdict is the commit's
            raise Refused(f"#{other['number']} is open with the same commit; close one of them")
    git("fetch", "-q", "origin", f"refs/pull/{number}/head", pr["base"]["ref"])
    base = git("merge-base", head, f"origin/{pr['base']['ref']}").decode().strip()
    need = requirements(base, head)
    problems = judge(pr, need, engine_versions(head), app_digest(head), {e: engine_digest(head, e) for e in ENGINES}, pages(f"repos/{repo}/issues/{number}/comments"),
                     pages(f"repos/{repo}/commits/{head}/check-runs", "check_runs"), pages(f"repos/{repo}/pulls/{number}/reviews"))
    return head, need, problems


def main() -> int:
    repo, number = os.environ["GITHUB_REPOSITORY"], int(sys.argv[1])
    pr = api(f"repos/{repo}/pulls/{number}")
    # The verdict is the commit's, so one about a change into another branch, which may need less, would count for main too.
    if pr["state"] != "open" or pr["base"]["ref"] != "main":
        print("Not an open pull request into main: nothing to decide.")
        return 0
    try:
        head, need, problems = evaluate(repo, number)
    except (Refused, KeyError, TypeError, AttributeError, ValueError) as e:
        head, need, problems = api(f"repos/{repo}/pulls/{number}")["head"]["sha"], None, [str(e) or type(e).__name__]
    lines = [f"Commit {head}", f"Needs: {json.dumps(need)}", *(f"- {p}" for p in problems)] + ([] if problems else ["May merge."])
    print("\n".join(lines))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("\n".join(lines) + "\n")
    text = f"{len(problems)} missing: {problems[0]}" if problems else "All evidence is there"
    if os.environ.get("GATE_POST") == "1":
        api(f"repos/{repo}/statuses/{head}", "-f", f"state={'failure' if problems else 'success'}", "-f", f"context={STATUS}",
            "-f", f"description={text[:140]}", "-f", f"target_url={os.environ['GATE_RUN_URL']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
