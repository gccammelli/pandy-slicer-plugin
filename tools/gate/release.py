#!/usr/bin/env python3
"""Releases, in two halves (tools/gate/README.md).

  release.py draft --notes FILE   on the machine with the signing key: builds main, signs, uploads a DRAFT release
  release.py publish VERSION      in .github/workflows/release.yml: checks the draft against the evidence, publishes it

Only the workflow may create v* tags, so a draft is as far as anyone gets without the evidence.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/gate"))
import gate  # noqa: E402

REPO = "gccammelli/pandy-slicer-plugin"
PACKAGE = "io.github.gccammelli.pandy.slicer"
CERTIFICATE = "389504096b87bb5b901d89e9afd3fc7d8668a75f16e90f2027f2618c820ed38c"  # every release so far; phones refuse another
ASSET = "pandy-slicer-plugin.apk"
ACTIONS_APP = 15368
TESTS = "unit-tests"
CHECKED = "release-apk"  # a status on the tagged commit; its description is the SHA-256 of the APK that passed
# The last release made before that status existed: raise it if another one comes out before this is merged.
FIRST = ("v0.1.6", "2b53015fad0a34cde9838ac167a7f118dbdd9be96212ac68729ba012080a6570")
GITHUB_HOST_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"  # api.github.com/meta


def version_of(commit: str) -> tuple:
    text = gate.show(commit, gate.VERSION_FILE)
    code, name = re.search(r"(?m)^\s*versionCode = (\d+)$", text), re.search(r'(?m)^\s*versionName = "([0-9.]+)"$', text)
    if not code or not name:
        raise gate.Refused("No version in " + gate.VERSION_FILE)
    return int(code.group(1)), name.group(1)


def build_tool(name: str) -> str:
    tools = sorted(Path(os.environ["ANDROID_HOME"], "build-tools").glob(f"*/{name}"), key=lambda p: [int(n) for n in re.findall(r"\d+", p.parent.name)])
    if not tools:
        raise gate.Refused(f"No {name} in the Android SDK")
    return str(tools[-1])


def output(*command) -> str:
    run = subprocess.run(command, capture_output=True, text=True)
    if run.returncode:
        raise gate.Refused(f"{Path(command[0]).name} failed: {(run.stderr or run.stdout).strip()[:300]}")
    return run.stdout


def apk_problems(certificates: str, badging: str, files: dict, tested: list, code: int, name: str) -> list:
    problems = []
    if re.findall(r"certificate SHA-256 digest: ([0-9a-f]{64})", certificates) == [] or \
            set(re.findall(r"certificate SHA-256 digest: ([0-9a-f]{64})", certificates)) != {CERTIFICATE}:
        problems.append("the APK isn't signed with the release key")
    if not badging.startswith(f"package: name='{PACKAGE}' versionCode='{code}' versionName='{name}' "):
        problems.append(f"the APK isn't {PACKAGE} {name} ({code})")
    if "application-debuggable" in badging:
        problems.append("the APK is a debug build")
    if not files or not tested or any(files != t for t in tested):
        problems.append("the APK's engines aren't the ones tested on the phone")
    return problems


def protection_problems(rules: list) -> list:
    """main's own protection, as GitHub reports it."""
    checks = {(c["context"], c.get("integration_id")) for r in rules if r["type"] == "required_status_checks" for c in r["parameters"]["required_status_checks"]}
    strict = any(r["type"] == "required_status_checks" and r["parameters"]["strict_required_status_checks_policy"] for r in rules)
    missing = {(gate.STATUS, ACTIONS_APP), (TESTS, ACTIONS_APP)} - checks
    problems = [f"main no longer requires {name}" for name, _ in sorted(missing)]
    if not any(r["type"] == "pull_request" and r["parameters"].get("required_review_thread_resolution") for r in rules):
        problems.append("main no longer requires review threads to be resolved")
    return problems + ([] if strict and any(r["type"] == "pull_request" for r in rules) else ["main accepts changes that skipped the gate"])


def not_passed(statuses: list, checks: list) -> list:
    """Which required checks a merged commit lacks. Without a bypass GitHub would have refused it, but only the owner can see who has one."""
    # Newest first. Only a workflow's token can post as github-actions[bot].
    verdicts = [s["state"] for s in statuses if s["context"] == gate.STATUS and s["creator"]["login"] == "github-actions[bot]"]
    tests = [c for c in checks if c["name"] == TESTS and c["app"]["id"] == ACTIONS_APP]
    newest = max(tests, key=lambda c: c["started_at"] or "", default={"conclusion": None})
    return [name for name, result in ((gate.STATUS, verdicts[0] if verdicts else None), (TESTS, newest["conclusion"])) if result != "success"]


def merge_problems(commit: str, last: str) -> tuple:
    """Every commit since the last release must be a pull request the gate passed. Returns the problems and the evidence."""
    problems, comments = [], []
    for sha in gate.git("rev-list", "--first-parent", f"{last}..{commit}").decode().split():
        merged = [p for p in gate.api(f"repos/{REPO}/commits/{sha}/pulls") if p["merge_commit_sha"] == sha and p["merged_at"] and p["base"]["ref"] == "main"]
        if len(merged) == 1:
            comments += gate.pages(f"repos/{REPO}/issues/{merged[0]['number']}/comments")
        # Merges from before the gate existed can't have passed it; the evidence for the whole app still has to be there.
        if "tools/gate/gate.py" not in gate.tree(f"{sha}^1"):
            continue
        if len(merged) != 1:
            problems.append(f"{sha[:9]} reached main without a pull request")
            continue
        head, number = merged[0]["head"]["sha"], merged[0]["number"]
        gate.git("fetch", "-q", "origin", f"refs/pull/{number}/head")
        if gate.git("rev-parse", f"{sha}^{{tree}}") != gate.git("rev-parse", f"{head}^{{tree}}"):
            problems.append(f"what #{number} merged isn't what was tested")
        problems += [f"#{number} merged without passing {name}" for name in
                     not_passed(gate.pages(f"repos/{REPO}/commits/{head}/statuses"), gate.pages(f"repos/{REPO}/commits/{head}/check-runs", "check_runs"))]
    return problems, comments


def earlier_evidence(last: str, app: str) -> list:
    """If the app is still what [last] released, its evidence is on older pull requests: back to the one that made it so."""
    comments = []
    for sha in gate.git("rev-list", "--first-parent", last).decode().split():
        if gate.app_digest(sha) != app:
            break
        for p in gate.api(f"repos/{REPO}/commits/{sha}/pulls"):
            if p["merge_commit_sha"] == sha and p["merged_at"] and p["base"]["ref"] == "main":
                comments += gate.pages(f"repos/{REPO}/issues/{p['number']}/comments")
    return comments


def push_tag(commit: str, tag: str):
    """With the deploy key that the tag ruleset makes an exception for; the workflow's own token may not create v* tags."""
    if not os.environ.get("RELEASE_KEY"):
        raise gate.Refused("RELEASE_KEY is missing from the release environment")
    with tempfile.TemporaryDirectory() as tmp:
        key, hosts = Path(tmp) / "key", Path(tmp) / "known_hosts"
        key.touch(mode=0o600)
        key.write_text(os.environ["RELEASE_KEY"].strip() + "\n")
        hosts.write_text(f"github.com {GITHUB_HOST_KEY}\n")
        ssh = f"ssh -i {key} -o IdentitiesOnly=yes -o UserKnownHostsFile={hosts} -o StrictHostKeyChecking=yes"
        run = subprocess.run(["git", "push", f"git@github.com:{REPO}.git", f"{commit}:refs/tags/{tag}"],
                             env={**os.environ, "GIT_SSH_COMMAND": ssh}, capture_output=True, text=True)
    if run.returncode:
        raise gate.Refused(f"the tag wasn't accepted: {run.stderr.strip()[:300]}")


def holds_only(release: dict, sha: str) -> bool:
    return [(a["name"], a.get("digest")) for a in release["assets"]] == [(ASSET, f"sha256:{sha}")]


def last_release() -> str:
    """The tag everything since is judged from. Someone could publish by hand on a tag that a broken-off run left behind, so its APK
    must be the one the workflow checked."""
    release = gate.api(f"repos/{REPO}/releases/latest")
    tag = release["tag_name"]
    commit = gate.git("rev-parse", f"{tag}^{{commit}}").decode().strip()
    checked = [s["description"] for s in gate.pages(f"repos/{REPO}/commits/{commit}/statuses")
               if s["context"] == CHECKED and s["state"] == "success" and s["creator"]["login"] == "github-actions[bot]"]
    if tag == FIRST[0]:
        checked = [FIRST[1]]
    if not any(holds_only(release, sha) for sha in checked):
        raise gate.Refused(f"{tag}'s APK isn't one this workflow checked")
    return tag


def undraft(release: str, commit: str, tag: str, sha: str) -> str:
    """Anyone who can edit the draft could have changed its APK since it was checked, so look right before and after."""
    if not holds_only(gate.api(release), sha):
        raise gate.Refused("the draft's APK isn't the one that was checked")
    try:
        try:
            done = gate.api(release, "-X", "PATCH", "-F", "draft=false", "-f", f"tag_name={tag}", "-f", f"target_commitish={commit}", "-f", "make_latest=true")
        except gate.Refused:
            done = gate.api(release)  # it may have been published all the same
        if not done["draft"] and not holds_only(done, sha):
            done = gate.api(release, "-X", "PATCH", "-F", "draft=true")
    except gate.Refused as e:
        raise gate.Refused(f"look at {tag} on GitHub: it may be published, with an APK that wasn't checked ({e})")
    if done["draft"]:
        raise gate.Refused(f"{tag} isn't published; it is still a draft")
    return done["html_url"]


def publish(args):
    commit = gate.git("rev-parse", "HEAD").decode().strip()
    gate.git("fetch", "-q", "--tags", "origin", "main")
    if gate.git("rev-parse", "origin/main").decode().strip() != commit:
        raise gate.Refused("main moved; run this again")
    code, name = version_of(commit)
    last = last_release()
    problems = [] if name == args.version else [f"main is version {name}, not {args.version}"]
    if code <= version_of(last)[0]:
        problems.append(f"versionCode {code} isn't higher than the one in {last}")
    tagged = bool(gate.git("tag", "--list", f"v{name}").strip())
    if tagged and gate.git("rev-parse", f"v{name}^{{commit}}").decode().strip() != commit:
        problems.append(f"v{name} exists already, on another commit")
    problems += protection_problems(gate.api(f"repos/{REPO}/rules/branches/main"))
    merges, comments = merge_problems(commit, last)
    problems += merges

    # The whole app as it will ship, both engines, whichever pull request the evidence was posted on.
    versions, app = gate.engine_versions(commit), gate.app_digest(commit)
    found = gate.records(comments + earlier_evidence(last, app))
    need = gate.requirements(last, commit)
    phones = gate.latest([r for r in found if r["app"] == app], "phone", "engine")
    for engine in gate.ENGINES:
        problems += gate.phone_problems(phones.get(engine), engine, versions[engine], need["catalog"].get(engine))
    for engine in need["parity"]:
        same = [r for r in found if r.get("engine_inputs") == gate.engine_digest(commit, engine)]
        record = gate.latest(same, "parity", "engine").get(engine)
        problems += gate.parity_problems(record, engine, versions[engine], gate.known_differences(commit, engine, versions[engine])) + gate.other_binary(phones.get(engine), record, engine)

    drafts = [r for r in gate.pages(f"repos/{REPO}/releases") if r["draft"] and r["tag_name"] == f"v{name}"]
    if len(drafts) != 1 or [a["name"] for a in drafts[0]["assets"]] != [ASSET]:
        raise gate.Refused("; ".join([*problems, f"there must be one draft release v{name} holding only {ASSET}"]))
    if drafts[0]["target_commitish"] != commit:
        problems.append("the draft was built from another commit; delete it and make a new one")
    with tempfile.TemporaryDirectory() as tmp:
        apk = Path(tmp) / ASSET
        with apk.open("wb") as f:
            subprocess.run(["gh", "api", f"repos/{REPO}/releases/assets/{drafts[0]['assets'][0]['id']}", "-H", "Accept: application/octet-stream"], stdout=f, check=True)
        problems += apk_problems(output(build_tool("apksigner"), "verify", "--print-certs", str(apk)), output(build_tool("aapt2"), "dump", "badging", str(apk)),
                                 gate.apk_files(apk), [phones[e]["apk_files"] for e in gate.ENGINES if e in phones], code, name)
        sha = hashlib.sha256(apk.read_bytes()).hexdigest()
    if problems:
        raise gate.Refused("; ".join(problems))
    if args.check_only:
        print(f"v{name} may be published.")
        return
    gate.api(f"repos/{REPO}/statuses/{commit}", "-f", "state=success", "-f", f"context={CHECKED}", "-f", f"description={sha}")  # for last_release()
    if not tagged:  # it is when an earlier run stopped before publishing
        push_tag(commit, f"v{name}")
    url = undraft(f"repos/{REPO}/releases/{drafts[0]['id']}", commit, f"v{name}", sha)
    print(f"Published {url} ({ASSET} sha256 {sha})")


def draft(args):
    gate.git("fetch", "-q", "--tags", "origin", "main")
    commit = gate.git("rev-parse", "HEAD").decode().strip()
    if commit != gate.git("rev-parse", "origin/main").decode().strip() or gate.git("status", "--porcelain", "-uall").strip():
        raise gate.Refused("Check out origin/main, with nothing uncommitted")
    _, name = version_of(commit)
    keystore = os.environ["PANDY_KEYSTORE"]
    if "PANDY_KEYSTORE_PASSWORD" not in os.environ:
        raise gate.Refused("PANDY_KEYSTORE_PASSWORD isn't set")
    # The build doesn't sign, so it isn't told how to.
    subprocess.run(["./gradlew", "-q", ":app:assembleRelease"], env={k: v for k, v in os.environ.items() if not k.startswith("PANDY_KEYSTORE")}, check=True)
    with tempfile.TemporaryDirectory() as tmp:
        aligned, apk = Path(tmp) / "aligned.apk", Path(tmp) / ASSET
        output(build_tool("zipalign"), "-f", "-p", "4", "app/build/outputs/apk/release/app-release-unsigned.apk", str(aligned))
        output(build_tool("apksigner"), "sign", "--ks", keystore, "--ks-key-alias", "pandy", "--ks-pass", "env:PANDY_KEYSTORE_PASSWORD", "--key-pass", "env:PANDY_KEYSTORE_PASSWORD", "--out", str(apk), str(aligned))
        sha = hashlib.sha256(apk.read_bytes()).hexdigest()
        notes = Path(tmp) / "notes.md"
        notes.write_text(Path(args.notes).read_text().rstrip() + f"\n\nSHA-256 of `{ASSET}`: `{sha}`\n")
        output("gh", "release", "create", f"v{name}", str(apk), "--repo", REPO, "--draft", "--target", commit, "--title", name, "--notes-file", str(notes))
    print(f"Draft v{name} is up. Publish it with: gh workflow run release.yml --repo {REPO} -f version={name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("draft")
    p.add_argument("--notes", type=os.path.abspath, required=True)
    p.set_defaults(run=draft)
    p = sub.add_parser("publish")
    p.add_argument("version")
    p.add_argument("--check-only", action="store_true")
    p.set_defaults(run=publish)
    args = parser.parse_args()
    if os.environ.get("PANDY_KEYSTORE"):
        os.environ["PANDY_KEYSTORE"] = os.path.abspath(os.environ["PANDY_KEYSTORE"])
    os.chdir(ROOT)
    os.environ.setdefault("ANDROID_HOME", str(Path.home() / "Android/Sdk"))
    try:
        args.run(args)
    except (gate.Refused, KeyError, TypeError, IndexError, ValueError, subprocess.CalledProcessError) as e:
        raise SystemExit("Refused: " + (str(e) if isinstance(e, gate.Refused) else f"{type(e).__name__}: {e}"))


if __name__ == "__main__":
    main()
