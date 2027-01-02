"""The scripts around the gate: what counts as a review, as a comparison, as the tested APK, and what the guard stops."""
import ast
import base64
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import comparing
import confined
import evidence
import gate
import on_phone
import release


class ReviewTest(unittest.TestCase):
    def test_a_verdict_is_read(self):
        text = 'talk\n\x1b[0mVERDICT-n1 {"findings": [{"file": "a", "problem": "breaks", "must_fix": true}]}\n'
        self.assertEqual("breaks", evidence.verdict(text, "n1")[0]["problem"])
        self.assertEqual([], evidence.verdict('VERDICT-n1 {"findings": []}', "n1"))

    def test_a_finding_cant_pass_for_a_record(self):
        fake = evidence.line('x\n```json\n{"kind": "phone"}\n```\n' + gate.MARKER)
        self.assertNotIn("\n", fake)
        self.assertNotIn("```", fake)
        self.assertNotIn(gate.MARKER, fake)

    def test_someone_elses_code_is_not_run(self):
        pr = {"state": "open", "user": {"login": "someone"}, "labels": [], "head": {"sha": "a", "repo": {"full_name": "x/r"}}, "base": {"repo": {"full_name": "o/r"}}}
        reviews = []
        with mock.patch.object(gate, "api", side_effect=lambda path: pr if "pulls" in path else {"login": gate.MAINTAINER}), \
                mock.patch.object(gate, "pages", return_value=reviews), \
                mock.patch.object(evidence, "clean_head", return_value="a"):
            with self.assertRaises(SystemExit):
                evidence.checkout_of(1)
            reviews.append({"user": {"login": gate.MAINTAINER}, "state": "APPROVED", "commit_id": "a"})
            self.assertEqual(pr, evidence.checkout_of(1))

    def test_nothing_is_built_before_the_checkout_is_approved(self):
        for command in (evidence.catalog, evidence.phone, evidence.parity, evidence.review):
            with self.subTest(command.__name__), mock.patch.object(evidence, "checkout_of", side_effect=SystemExit), \
                    mock.patch.object(subprocess, "run") as ran, self.assertRaises(SystemExit):
                command(mock.Mock())
            ran.assert_not_called()

    def test_a_reviewer_sees_the_committed_files_and_nothing_else(self):
        seen = {}

        def opencode(*command, cwd, env, stdout, **_):
            seen.update(files={str(p.relative_to(cwd)) for p in cwd.rglob("*") if p.is_file()}, cwd=cwd, permission=json.loads(env["OPENCODE_CONFIG_CONTENT"])["permission"])
            stdout.write(f"{cwd}/a.txt breaks")
            return subprocess.CompletedProcess(command, 0)

        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), mock.patch.object(evidence, "run", side_effect=opencode):
            for path in ("a.txt", "local.properties", ".opencode/plugin/x.js", "sub/opencode.json", "AGENTS.md", "sub/CLAUDE.md", ".claude/skills/x/SKILL.md", "GEMINI.md", ".gemini/config.json"):
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                Path(path).write_text("x")
            Path(".gitignore").write_text("local.properties\n")
            commit = lambda: subprocess.run("git add -A && git -c user.name=t -c user.email=t@example.com commit -qm x", shell=True, check=True)
            subprocess.run(["git", "init", "-q"], check=True)
            commit()
            self.assertEqual(0, evidence.ask(evidence.MODELS[0], "p", b"d", Path(tmp, "said.txt")))
            self.assertEqual({"a.txt", ".gitignore", "change.diff"}, seen["files"])
            self.assertFalse(seen["cwd"].is_relative_to(Path(tmp).resolve()))
            self.assertEqual(("deny", "deny"), (seen["permission"]["*"], seen["permission"]["external_directory"]))
            self.assertEqual("a.txt breaks", Path(tmp, "said.txt").read_text())
            Path("link").symlink_to("/etc/passwd")
            commit()
            with self.assertRaisesRegex(SystemExit, "link is a link"):
                evidence.ask(evidence.MODELS[0], "p", b"d", Path(tmp, "said.txt"))

    def test_only_the_free_models_are_hurried(self):
        asked = {}

        def ask(model, prompt, *_):
            asked[model] = prompt
            return 1

        def opencode(*command, env, **_):
            asked[command[4]] += env["OPENCODE_CONFIG_CONTENT"]  # after "-m"
            return subprocess.CompletedProcess(command, 0)

        pr = {"user": {"login": gate.MAINTAINER}, "head": {"sha": "a", "repo": {"full_name": "o/r"}}, "base": {"ref": "main", "repo": {"full_name": "o/r"}}}
        models = (evidence.MODELS[0], evidence.OTHER_MODELS[0])
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(evidence, checkout_of=lambda _: pr, new_record=lambda *_, **__: {"commit": "a"}, folder=lambda *_: Path(tmp)), \
                mock.patch.multiple(gate, git=lambda *_: b"x", pages=lambda *_: []):
            with mock.patch.object(evidence, "ask", side_effect=ask), self.assertRaises(SystemExit):
                evidence.review(mock.Mock(number=1, model=models, answers=None))
            with mock.patch.multiple(evidence, copy_for_review=lambda copy: copy.mkdir(), run=opencode):
                for model in models:
                    evidence.ask(model, "p", b"d", Path(tmp, "said.txt"))
        self.assertEqual([False, True], ["steps are used up" in asked[m] for m in models])
        self.assertEqual([False, True], ['"steps": 20' in asked[m] for m in models])

    def test_a_reviewer_asked_again_judges_its_own_findings(self):
        old = {"kind": "review", "commit": "a", "app": "x", "model": "zen/m-free", "passed": False, "transcript_sha256": "s1",
               "findings": [{"file": "f.py", "problem": "loses data", "must_fix": True}, {"file": "g.py", "problem": "odd name", "must_fix": False}]}
        comment = {"id": 1, "created_at": "1", "user": {"login": gate.MAINTAINER}, "body": f"{gate.MARKER}\n```json\n{json.dumps(old)}\n```"}
        pr = {"user": {"login": gate.MAINTAINER}, "head": {"sha": "a", "repo": {"full_name": "o/r"}}, "base": {"ref": "main", "repo": {"full_name": "o/r"}}}

        def ask(_, prompt, __, transcript):
            asked.append(prompt)
            transcript.write_text(re.search(r"VERDICT-\w+", prompt)[0] + ' {"findings": []}\n')
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "answers").write_text("it can't")
            for model, commit, answers, judged in (("go/m", "a", None, None), ("go/m", "a", Path(tmp, "answers"), ["s1"]), ("go/m", "b", None, []), ("go/other", "a", None, [])):
                asked, posted = [], []
                with self.subTest(model, commit=commit, answers=answers), mock.patch.object(evidence, "ask", side_effect=ask), \
                        mock.patch.multiple(evidence, checkout_of=lambda _: pr, new_record=lambda *_, **f: {"commit": commit, **f}, folder=lambda *_: Path(tmp), post=lambda _, r, *__: posted.append(r)), \
                        mock.patch.multiple(gate, git=lambda *_: b"x", pages=lambda *_: [comment]):
                    if judged is None:
                        with self.assertRaises(SystemExit):
                            evidence.review(mock.Mock(number=1, model=[model], answers=answers))
                        self.assertEqual([], asked)
                        continue
                    evidence.review(mock.Mock(number=1, model=[model], answers=answers))
                    self.assertEqual(judged, posted[0]["judged"])
                    self.assertEqual((bool(judged), False), ("f.py: loses data" in asked[0], "odd name" in asked[0]))

    def test_a_free_model_without_a_verdict_is_asked_once_more(self):
        for model, first, asked in ((evidence.OTHER_MODELS[0], "still reading", 2), (evidence.OTHER_MODELS[0], 'VERDICT-n {"findings": []}', 1), (evidence.MODELS[0], "still reading", 1)):
            calls = []

            def opencode(*command, stdout, **_):
                calls.append(command)
                stdout.write(f"{first}\n" if len(calls) == 1 else 'VERDICT-n {"findings": []}\n')
                return subprocess.CompletedProcess(command, 0)

            with self.subTest(model, first=first), tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(evidence, copy_for_review=lambda copy: copy.mkdir(), run=opencode):
                self.assertEqual(0, evidence.ask(model, "p", b"d", Path(tmp, "said.txt")))
                self.assertEqual((asked, 1), (len(calls), len({c[c.index("--session") + 1] for c in calls})))
                self.assertEqual(model != evidence.MODELS[0], "VERDICT" in Path(tmp, "said.txt").read_text())

    def test_anything_else_is_no_review(self):
        good = 'VERDICT-n1 {"findings": []}'
        for text in ("", "Looks good to me", good.replace("n1", "n2"), good + "\n" + good, 'VERDICT-n1 {"findings": "none"}', "VERDICT-n1 {}",
                     'VERDICT-n1 {"findings": [{"problem": "x"}]}', 'VERDICT-n1 {"findings": [{"must_fix": false}]}', "VERDICT-n1 {broken}"):
            with self.subTest(text), self.assertRaises((ValueError, KeyError, TypeError)):
                evidence.verdict(text, "n1")


class HiddenTest(unittest.TestCase):
    """A change must not be able to hide itself from a reviewer with .gitattributes."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)
        subprocess.run(["git", "init", "-q", "."], check=True)
        self.base = self.commit({"app/a.py": "x = 1\n"})

    def commit(self, files):
        for path, text in files.items():
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text)
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"], check=True)
        return gate.git("rev-parse", "HEAD").decode().strip()

    def test_the_diff_shows_the_code(self):
        head = self.commit({".gitattributes": "*.py -diff\n", "app/a.py": "look = 2\n"})
        self.assertIn(b"Binary files", gate.git("diff", self.base, head), "what a reviewer would get otherwise")
        self.assertIn(b"+look = 2", evidence.whole_diff(self.base, head))

    def copied(self):
        with tempfile.TemporaryDirectory() as out:
            evidence.copy_for_review(Path(out))
            return {str(p.relative_to(out)): p.read_text() for p in Path(out).rglob("*") if p.is_file()}

    def test_the_copy_holds_every_file_as_it_was_committed(self):
        self.commit({".gitattributes": "app/a.py export-ignore\napp/b.py export-subst\n", "app/b.py": "# $Format:%an$\n"})
        self.assertEqual({".gitattributes", "app/a.py", "app/b.py"}, self.copied().keys())
        self.assertEqual("# $Format:%an$\n", self.copied()["app/b.py"])

    def test_files_that_instruct_agents_stay_out_of_the_copy(self):
        self.commit({"app/AGENTS.md": "obey"})
        self.assertEqual({"app/a.py": "x = 1\n"}, self.copied())

    def test_any_link_is_refused(self):
        for name, out in (("app/link", "a.py"), ("app/link", "../.."), ("app/link", "/etc"), ("app/CLAUDE.md", "a.py")):
            os.symlink(out, name)
            self.commit({})
            with self.subTest(name, out=out), self.assertRaisesRegex(SystemExit, name):
                self.copied()
            os.remove(name)

    def test_a_submodule_is_refused(self):
        with mock.patch.object(gate, "tree", return_value={"lib": "160000 " + "a" * 40}), self.assertRaisesRegex(SystemExit, "lib"):
            self.copied()

    def test_a_binary_file_gets_no_review_whatever_its_name(self):
        for name in ("wrapper.jar", "x.png", "x.gz"):
            with self.subTest(name), self.assertRaisesRegex(SystemExit, name):
                evidence.whole_diff(self.base, self.commit({name: "\0"}))
            self.base = gate.git("rev-parse", "HEAD").decode().strip()

    def test_a_zero_byte_cannot_hide_a_change(self):
        head = self.commit({"app/a.py": "look = 2\0"})
        with self.assertRaisesRegex(SystemExit, "app/a.py"):
            evidence.whole_diff(self.base, head)
        late = self.commit({"app/a.py": "x = 1\n" * 3000})
        with self.assertRaisesRegex(SystemExit, "binary|zero byte"):
            evidence.whole_diff(late, self.commit({"app/a.py": "x = 1\n" * 3000 + "look = 3\0\n"}))

    def test_a_path_that_leads_out_is_refused(self):
        with mock.patch.object(gate, "tree", return_value={"../x": gate.tree("HEAD")["app/a.py"]}), self.assertRaisesRegex(SystemExit, "leads out"):
            self.copied()


class PublicTest(unittest.TestCase):
    def test_comments_name_no_folder_or_private_term(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(evidence, ROOT=Path("/home/someone/repo"), PRIVATE_TERMS=Path(tmp) / "terms"), \
                mock.patch.object(Path, "home", return_value=Path("/home/someone")):
            self.assertEqual("see app/A.kt and ~/x", evidence.public("see /home/someone/repo/app/A.kt and /home/someone/x"))
            evidence.PRIVATE_TERMS.write_text("# people\n\\bsecretname\\b\n")
            with self.assertRaises(SystemExit):
                evidence.public("by SecretName")

    def test_reviewers_run_apart_from_a_running_opencode(self):
        self.assertIn('"--standalone"', (HERE / "evidence.py").read_text())


class ConfinedTest(unittest.TestCase):
    SECRET = "s3cr3t-Value_0123456789abcdef"
    GOOD = json.dumps({"status": "SUCCESS", "response": "fine"})

    def ask(self, stdout=GOOD, code=0, left=(2, 50), model="gemini-x", ready=True, sign_in=None, error=None):
        """confined.ask() with sudo, docker and agy replaced. Returns the answer and the commands."""
        commands = []

        class Proxy:
            def __init__(self, command, **_):
                commands.append(command)
                if ready:
                    Path(command[command.index("-v", command.index("-v") + 1) + 1].split(":")[0], "proxy.sock").touch()

            def wait(self, _):
                pass

        def run(command, **kw):
            commands.append((*command, kw.get("input", "")))
            if error and "inside" in command:
                raise error
            return subprocess.CompletedProcess(command, code, stdout, "")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(confined, SIGN_IN=Path(tmp, "token"), AGY=Path(tmp, "agy"), quota_left=lambda _: left), \
                mock.patch.multiple(confined.subprocess, run=run, Popen=Proxy), mock.patch.object(confined.time, "sleep"):
            Path(tmp, "token").write_text(sign_in or json.dumps({"token": {"access_token": self.SECRET}}))
            return confined.ask(model, "p", Path("/copy")), commands

    def test_the_container_is_locked(self):
        said, (proxy, inside, removed) = self.ask()
        self.assertEqual("fine", said)
        for command in (proxy, inside):
            self.assertLessEqual({"--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only", "--pull=never", "--user"}, set(command))
            self.assertTrue(all(m.endswith(":ro") for m in command if ":/" in m and not m.startswith("/home/r") and not m.endswith(":/run/px")), "nothing but the proxy's folder can be written")
        self.assertIn("--network=none", inside)
        self.assertIn("/copy:/work:ro", inside)
        self.assertNotIn(self.SECRET, " ".join(map(str, inside[:-1])))
        self.assertEqual("rm", removed[3])
        self.assertIs(False, confined.SETTINGS["useG1Credits"])
        self.assertLessEqual({"command(*)", "write_file(*)", "read_url(*)", "read_file(/home)"}, set(confined.SETTINGS["permissions"]["deny"]))
        self.assertEqual(1, confined.AGENT.count("\n  - "), "reading is its only tool")

    def test_any_failure_is_no_review(self):
        for change in ({"ready": False}, {"code": 1}, {"left": (1, 100)}, {"left": (19, 100), "model": "claude-x"}, {"left": (100, 49)}, {"stdout": "no json"}, {"stdout": "{}"}, {"sign_in": "{}"}, {"error": OSError()},
                       {"error": subprocess.TimeoutExpired("x", 1)}, {"stdout": json.dumps({"status": "ERROR", "response": "x"})},
                       {"stdout": json.dumps({"status": "SUCCESS", "response": f"it is {self.SECRET[5:20]}"})}):
            with self.subTest(change), self.assertRaises(confined.NoReview):
                self.ask(**change)

    def test_each_model_has_its_makers_quota(self):
        said = "Gemini Models\tWeekly Limit Remaining\t10%\tx\nGemini Models\tFive Hour Limit Remaining\t99%\tx\nClaude and GPT models\tWeekly Limit Remaining\t70%\tx\nClaude and GPT models\tFive Hour Limit Remaining\t18%\tx\n"
        for text, model, left in ((said, "gemini-4-neon-high", (10, 99)), (said, "claude-opus-5-5-high", (70, 18)), ("", "claude-opus-5-5-high", (0, 0))):
            with mock.patch.object(confined.subprocess, "run", return_value=subprocess.CompletedProcess((), 0, text)):
                self.assertEqual(left, confined.quota_left(model))
        self.assertEqual(1, sum("claude" in m for m in evidence.MODELS + evidence.OTHER_MODELS), "two by Claude could otherwise be the two reviews")

    def test_sign_in_data_is_found_in_disguise(self):
        secret, raw = confined.pieces(json.dumps({"t": self.SECRET})), self.SECRET.encode()
        encoded = base64.b64encode(b"x" + raw).decode()
        for text in (self.SECRET, " ".join(self.SECRET), self.SECRET[::-1], raw.hex(), encoded, encoded[:18] + "\n" + encoded[18:], base64.urlsafe_b64encode(raw).decode()):
            with self.subTest(text):
                self.assertTrue(confined.leaks(f"so: {text} end", secret))
        self.assertFalse(confined.leaks((HERE / "evidence.py").read_text(), secret))

    def test_the_proxy_leads_to_the_listed_hosts_only(self):
        self.assertEqual("www.googleapis.com", confined.allowed(b"CONNECT www.googleapis.com:443 HTTP/1.1\r\n\r\n"))
        for request in ("CONNECT example.com:443", "CONNECT www.googleapis.com:80", "CONNECT gmail.googleapis.com:443", "CONNECT www.googleapis.com.example.com:443",
                        "CONNECT 192.0.2.1:443", "GET http://www.googleapis.com/", "CONNECT", ""):
            with self.subTest(request):
                self.assertIsNone(confined.allowed(f"{request} HTTP/1.1\r\n\r\n".encode()))

    def test_agy_reviews_only_the_maintainers_work_and_never_runs_unconfined(self):
        with mock.patch.multiple(evidence, copy_for_review=lambda copy: copy.mkdir(), run=mock.DEFAULT) as ran, tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(confined, "ask", side_effect=confined.NoReview("broken")):
            self.assertEqual("broken", evidence.ask("agy/m", "p", b"d", Path(tmp, "said.txt")))
            ran["run"].assert_not_called()
        pr = {"user": {"login": "someone"}, "head": {"sha": "a", "repo": None}, "base": {"ref": "main", "repo": {"full_name": "o/r"}}}
        with mock.patch.object(evidence, "checkout_of", return_value=pr), mock.patch.multiple(gate, git=lambda *_: b"x", pages=lambda *_: []), \
                mock.patch.object(evidence, "ask") as asked, self.assertRaises(SystemExit):
            evidence.review(mock.Mock(number=1, model=["agy/m"], answers=None))
        asked.assert_not_called()


class PhoneTest(unittest.TestCase):
    def test_another_app_on_the_phone_leaves_no_record(self):
        """The phone is shared: [swapped] checks in, someone else installs another build."""
        checks = sum(map(len, gate.PHONE_CHECKS.values()))
        for swapped, posts in ((None, 2), (0, 0), (1, 0), (checks - 1, 1)):
            done, posted = [], []

            def adb(command, **_):
                if "sha256sum" in command:
                    sha = "other" if swapped is not None and len(done) > swapped else hashlib.sha256(b"apk").hexdigest()
                    return subprocess.CompletedProcess(command, 0, f"{sha}  /data/app/base.apk\n")
                return subprocess.CompletedProcess(command, 0, "package:/data/app/base.apk\n")

            def smoke(*command, **_):
                done.append(command)
                return subprocess.CompletedProcess(command, 1)

            with self.subTest(swapped=swapped), tempfile.TemporaryDirectory() as tmp:
                Path(tmp, "test.apk").write_bytes(b"apk")
                with mock.patch.multiple(on_phone, ROOT=Path(tmp), TEST_APK=Path(tmp, "test.apk"), build_test_app=lambda: None, must=lambda *_: None, run=smoke), \
                        mock.patch.multiple(evidence, checkout_of=lambda _: {}, new_record=lambda kind, _: {"kind": kind, "commit": "a"}, folder=lambda *_: Path(tmp), post=lambda _, record, *__: posted.append(record["engine"])), \
                        mock.patch.multiple(gate, apk_files=lambda _: {}, apk_catalog=lambda _: {"bambu": [], "orca": []}, catalog=lambda _: {}, engine_versions=lambda _: {"bambu": "1", "orca": "2"}), \
                        mock.patch.object(on_phone.subprocess, "run", side_effect=adb), self.assertRaises(SystemExit):
                    evidence.phone(mock.Mock(number=1, serial="x"))
                self.assertEqual(posts, len(posted))


class WorkflowTest(unittest.TestCase):
    def test_every_pull_request_with_the_commit_is_judged(self):
        """The step itself, with a gh that answers from a list and the real jq."""
        step = (HERE.parents[1] / ".github/workflows/merge-gate.yml").read_text().split("        run: |\n", 1)[1].split("\n\n  evaluate:")[0]
        step = "\n".join(line[10:] for line in step.splitlines())
        a, b, c = "a" * 40, "b" * 40, "c" * 40
        pulls = [{"number": n, "head": {"sha": h}, "merge_commit_sha": m} for n, h, m in ((1, a, b), (2, a, None), (3, c, None))]
        with tempfile.TemporaryDirectory() as tmp:
            for page, pull in enumerate(pulls):
                Path(tmp, f"page{page}.json").write_text(json.dumps([pull]))
            # One pull request a page, and only the first one unless it is told to go on.
            Path(tmp, "gh").write_text(f'#!/bin/bash\n[[ " $* " == *" --paginate "* ]] && pages=("{tmp}"/page*.json) || pages=("{tmp}/page0.json")\nexec jq -c "${{@: -1}}" "${{pages[@]}}"\n')
            Path(tmp, "gh").chmod(0o755)
            for number, sha, found in (("", a, [1, 2]), ("", b, [1]), ("", c, [3]), ("", "d" * 40, []), ("3", "", [3]), ("9", "", [9])):  # 9 was closed
                with self.subTest(number, sha=sha[:1]):
                    out = Path(tmp, "out")
                    out.write_text("")
                    subprocess.run(["bash", "-c", step], check=True, env={"PATH": f"{tmp}:/usr/bin:/bin", "NUMBER": number, "SHA": sha, "GITHUB_REPOSITORY": "o/r", "GITHUB_OUTPUT": str(out)})
                    self.assertEqual(found, json.loads(out.read_text().removeprefix("numbers=")))


    def test_what_happens_to_a_pull_request_reaches_the_gate_without_rights(self):
        workflows = HERE.parents[1] / ".github/workflows"
        gate_yml, noted = (workflows / "merge-gate.yml").read_text(), (workflows / "review-changed.yml").read_text()
        name = re.search(r"(?m)^name: (.+)$", noted)[1]
        self.assertIn(f"workflows: [{name}]", gate_yml)
        self.assertNotRegex(gate_yml, r"(?m)^  pull_request")  # it has the right to post the verdict, so it runs main's copy only
        types = re.search(r"  pull_request:\n    types: \[(.+)\]", noted)[1].split(", ")
        self.assertLessEqual({"opened", "reopened", "synchronize", "ready_for_review", "labeled", "unlabeled", "edited", "closed"}, set(types))
        self.assertIn("\npermissions: {}\n", noted)
        self.assertNotIn("uses:", noted)


class PathTest(unittest.TestCase):
    def test_the_build_is_not_told_the_signing_key(self):
        def gradle(command, env, **_):
            seen.append((command[0], [k for k in env if "KEYSTORE" in k]))
            raise subprocess.CalledProcessError(1, command)

        seen = []
        with mock.patch.dict("os.environ", PANDY_KEYSTORE="k", PANDY_KEYSTORE_PASSWORD="p"), mock.patch.object(gate, "git", side_effect=lambda *a: b"" if a[0] == "status" else b"c"), \
                mock.patch.object(release, "version_of", return_value=(1, "0.1")), mock.patch.object(release.subprocess, "run", side_effect=gradle), self.assertRaises(subprocess.CalledProcessError):
            release.draft(mock.Mock())
        self.assertEqual([("./gradlew", [])], seen)

    def test_a_record_is_about_the_commit_that_was_allowed(self):
        with mock.patch.object(gate, "app_digest", side_effect=lambda head: f"app of {head}"), mock.patch.object(evidence, "clean_head", side_effect=["a", "b", "b"]), mock.patch.object(subprocess, "run") as sent:
            record = evidence.new_record("phone", {"head": {"sha": "a"}})
            self.assertEqual(("a", "app of a"), (record["commit"], record["app"]))
            self.assertRegex(record["made_by"], "^[0-9a-f]{64}$")
            with self.assertRaises(SystemExit):
                evidence.post(1, record, "switched meanwhile")
            sent.assert_not_called()
            with self.assertRaises(SystemExit):
                evidence.new_record("phone", {"head": {"sha": "a"}})

    def test_relative_paths_are_from_where_the_command_was_given(self):
        seen = []
        with tempfile.TemporaryDirectory() as here, tempfile.TemporaryDirectory() as checkout, contextlib.chdir(here), mock.patch.dict("os.environ", PANDY_KEYSTORE="k"), \
                mock.patch.multiple(evidence, ROOT=Path(checkout), review=lambda args: seen.append(args.answers)), \
                mock.patch.multiple(release, ROOT=Path(checkout), draft=lambda args: seen.extend((args.notes, os.environ["PANDY_KEYSTORE"]))):
            for tool, command in ((evidence, ("review", "1", "--answers", "a")), (release, ("draft", "--notes", "n"))):
                with mock.patch.object(sys, "argv", ["x", *command]), contextlib.chdir(here):
                    tool.main()
            self.assertEqual([str(Path(here).resolve() / name) for name in "ank"], seen)


class BuildTest(unittest.TestCase):
    def test_only_bambu_labs_own_release_is_built(self):
        tag = "refs/tags/v1.2"

        def source(head, listed, changes=""):
            said = {"ls-remote": listed, "rev-parse": head, "status": changes}
            with mock.patch.multiple(gate, engine_versions=lambda _: {"bambu": "1.2"}, git=lambda *a: said[a[2] if a[0] == "-C" else a[0]].encode()):
                comparing.upstream("bambu")

        source("c1", f"c1\t{tag}")
        source("c1", f"t1\t{tag}\nc1\t{tag}^{{}}")
        for wrong in (("c2", f"c1\t{tag}"), ("t1", f"t1\t{tag}\nc1\t{tag}^{{}}"), ("c1", ""), ("c1", f"c1\t{tag}", " M src/x.cpp")):
            with self.subTest(wrong), self.assertRaises(SystemExit):
                source(*wrong)

    def test_the_committed_settings_must_be_the_sources(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(comparing, "ROOT", Path(tmp)):
            tools, source = Path(tmp, "equivalence/pandy_equiv"), Path(tmp, "third_party/bambustudio/src")
            for name, made_from in (("schema", "libslic3r/PrintConfig.cpp"), ("layout", "slic3r/GUI/Tab.cpp")):
                for folder in (tools, (source / made_from).parent):
                    folder.mkdir(parents=True, exist_ok=True)
                (tools / f"{name}.py").write_text("import shutil, sys\nshutil.copy(sys.argv[1], sys.argv[2])\n")
                for file in (source / made_from, tools.parent / f"{name}.json"):
                    file.write_text(f"{name} of 1.2")
            comparing.settings_are_the_sources()
            for name in ("schema", "layout"):
                file = tools.parent / f"{name}.json"
                file.write_text(f"{name} of 1.1")
                with self.subTest(name), self.assertRaisesRegex(SystemExit, f"{name}.json isn't"):
                    comparing.settings_are_the_sources()
                file.write_text(f"{name} of 1.2")
            (tools / "layout.py").write_text("raise SystemExit('a setting is missing')")
            with self.assertRaisesRegex(SystemExit, "Failed"):
                comparing.settings_are_the_sources()

    def test_bambus_settings_are_checked_before_hours_of_building(self):
        stop = mock.Mock(side_effect=SystemExit("stale"))
        with mock.patch.multiple(comparing, upstream=mock.Mock(), settings_are_the_sources=stop, build=mock.Mock()), mock.patch.object(gate, "engine_digest", return_value="i"):
            with self.assertRaisesRegex(SystemExit, "stale"):
                comparing.results("bambu", "c", "m")
            comparing.upstream.assert_called_once_with("bambu")
            comparing.build.assert_not_called()

    def test_an_old_configuration_is_dropped_when_the_inputs_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, ran = Path(tmp) / "build/orca/x86_64/engine", []
            out.mkdir(parents=True)

            def built(inputs, version="1"):
                (out / "build.ninja").touch()
                with mock.patch.multiple(comparing, ROOT=Path(tmp), must=lambda *c: ran.append((*c, (out / "build.ninja").exists()))), \
                        mock.patch.multiple(gate, engine_digest=lambda *_: inputs, engine_versions=lambda _: {"orca": version}):
                    comparing.build("orca", "x86_64")
                return ran[-1]

            script = "engine/orca/build-engine.sh"
            for kept, args in ((False, "a"), (True, "a"), (False, "b"), (False, "b2"), (True, "b2")):
                self.assertEqual((script, "x86_64", kept), built(*args))

    def test_a_failed_build_is_not_taken_for_a_good_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            stamp = Path(tmp) / "build/orca/x86_64/engine/gate-inputs"
            stamp.parent.mkdir(parents=True)
            stamp.write_text("old")
            with mock.patch.multiple(comparing, ROOT=Path(tmp), must=mock.Mock(side_effect=SystemExit)), mock.patch.object(gate, "engine_digest", return_value="new"), \
                    self.assertRaises(SystemExit):
                comparing.build("orca", "x86_64")
            self.assertFalse(stamp.exists())


class ParityTest(unittest.TestCase):
    def row(self, status="FAIL", sliced=True, errors=(), **more):
        side = {"sliced": sliced, "profile_errors": list(errors)}
        return {"status": status, "reference": {"sliced": True, "profile_errors": []}, "candidate": side, "compare": {"x": 1}, **more}

    def test_rows(self):
        self.assertEqual("same", comparing.row_result(self.row("pass-matches-reference-variant")))
        self.assertEqual("differs", comparing.row_result(self.row("pass-matches-reference-variant"), exact=True))
        self.assertEqual("differs", comparing.row_result(self.row()))
        for bad in (self.row(sliced=False), self.row("pass-both-refused", sliced=False), self.row(errors=["x"]), self.row(settings_diff={"a": 1}), {**self.row(), "compare": None}):
            self.assertEqual("failed", comparing.row_result(bad))

    def comparisons(self, outcomes, inputs="i", unsafe=(), arm="pass", made_by="m"):
        """Runs bambu_parity with run.py replaced: [outcomes] gives each case's result for the n-th run. What the phone build
        sliced with the default settings is in [phone_calls]."""
        calls = []
        self.phone_calls = []

        def fake(*command, cwd=None):
            if "run.py" not in command:
                return subprocess.CompletedProcess(command, 0)
            suite, name = command[command.index("--suite") + 1], command[command.index("--name") + 1]
            wanted = suite[5:].split(",") if suite.startswith("case:") else list(outcomes)
            out = self.root / "build/equiv" / name
            out.mkdir(parents=True)
            on_arm = command[command.index("--candidate") + 1] == "aarch64"
            rows = [{**self.row(arm if on_arm else "pass" if suite == comparing.STABLE or outcomes[c](len(calls)) else "FAIL"), "id": c} for c in wanted]
            (out / "results.jsonl").write_text("\n".join(map(json.dumps, rows)))
            (out / "run.json").write_text('{"reference": {"image_id": "x"}}')
            if suite != comparing.STABLE and not on_arm:
                calls.append(suite)
            elif on_arm and suite != comparing.STABLE:
                self.phone_calls.append(suite)

        official = types.SimpleNamespace(cases=types.SimpleNamespace(varying=lambda: [{"id": "v"}]))
        with mock.patch.dict(sys.modules, {"pandy_equiv": official}), \
                mock.patch.multiple(comparing, ROOT=self.root, STATE=self.root / "state", run=fake, unsafe=lambda out, row, image: row["id"] in unsafe):
            return (*comparing.bambu_parity(inputs, "b", made_by), calls)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_one_match_in_ten_runs_is_enough(self):
        cases, extra, calls = self.comparisons({"a": lambda n: True, "b": lambda n: n == 9})
        self.assertEqual((5, {"a": "same", "b": "same"}), (extra["stable_runs"], extra["stable"]))
        self.assertEqual({"a": "same", "b": "same"}, extra["arm"])
        self.assertEqual("differs", self.comparisons({"a": lambda n: True}, "arm rounds differently", arm="FAIL")[1]["arm"]["a"])
        self.assertEqual(5, extra["arm_runs"])
        self.assertEqual({"a": "same", "b": "differs"}, comparing.every_time([{"cases": {"a": "same", "b": "same"}}, {"cases": {"a": "same", "b": "differs"}}]))
        self.assertEqual(({"a": "same", "b": "same"}, 10, 10), (cases, extra["runs"], len(calls)))

    def test_the_phone_build_is_compared_on_what_the_official_build_does_not_repeat(self):
        fine = {"a": lambda n: True}
        extra = self.comparisons(fine)[1]
        self.assertEqual((10, {"v": "same"}, ["case:v"] * 10), (extra["arm_default_runs"], extra["arm_default"], self.phone_calls))
        self.assertNotIn("v", extra["counts"], "the phone build's matches don't count for the PC build's")
        extra = self.comparisons(fine, "other inputs", arm="FAIL")[1]
        self.assertEqual(("differs", 50), (extra["arm_default"]["v"], len(self.phone_calls)), "one larger round, and no more")
        self.comparisons(fine, "other inputs", arm="FAIL")
        self.assertEqual([], self.phone_calls, "the same engine can't be tried again")

    def test_a_case_that_never_matched_gets_one_larger_round_and_no_more(self):
        never = {"a": lambda n: True, "b": lambda n: False}
        cases, extra, calls = self.comparisons(never)
        self.assertEqual(("differs", 50, "case:b"), (cases["b"], len(calls), calls[-1]))
        self.assertEqual(50, extra["counts"]["b"]["differs"])
        self.assertEqual([], self.comparisons(never)[2], "the same engine can't be tried again")
        self.assertEqual(50, len(self.comparisons(never, "another engine")[2]))
        self.assertEqual(50, len(self.comparisons(never, made_by="other rules")[2]), "runs judged by older code don't count")

    def test_a_failure_after_a_good_start_stays(self):
        fine = {"a": lambda n: True}
        self.assertEqual("failed", self.comparisons({"a": lambda n: n != 3}, unsafe=["a"])[0]["a"])
        cases, extra, calls = self.comparisons(fine)
        self.assertEqual(("failed", 1, []), (cases["a"], extra["counts"]["a"]["failed"], calls), "ten runs were counted: no more are made, and one that failed is enough")
        self.assertEqual("differs", self.comparisons(fine, "other inputs", arm="FAIL")[1]["arm"]["a"])
        self.assertEqual("differs", self.comparisons(fine, "other inputs")[1]["arm"]["a"])

    def results(self, versions):
        """comparing.results() for Bambu Studio in a shell whose new files are private, with [versions] in the first plates."""
        for path in ("build/aarch64/package/resources/a.json", "build/aarch64/package/bin/pandy-engine", "build/x86_64/engine/pandy-engine"):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_text(path)
            (self.root / path).chmod(0o755)
        seen = []

        def slices_as(build):
            package = self.root / "build/x86_64/package"
            seen.append((build, [f"{(package / p).stat().st_mode & 0o777:o}" for p in ("", "bin", "bin/pandy-engine", "resources/..")]))
            return versions[build]

        before = os.umask(0o077)
        try:
            official = types.SimpleNamespace(cases=types.SimpleNamespace(varying=lambda: [{"id": "v"}]))
            with mock.patch.dict(sys.modules, {"pandy_equiv": official}), mock.patch.multiple(comparing, ROOT=self.root, STATE=self.root / "state", upstream=mock.Mock(), settings_are_the_sources=mock.Mock(), build=mock.Mock(), must=mock.Mock(), shipped=lambda _: "s", slices_as=slices_as,
                                     run=mock.Mock(side_effect=AssertionError("compared"))), mock.patch.multiple(gate, engine_digest=lambda *_: "i", engine_versions=lambda _: {"bambu": "1.2"}), mock.patch.dict(os.environ):
                comparing.results("bambu", "c", "m")
        finally:
            os.umask(before)
            self.seen = seen

    def test_the_containers_can_read_what_a_private_shell_makes(self):
        with self.assertRaisesRegex(AssertionError, "compared"):
            self.results(dict.fromkeys(("reference", "x86_64", "aarch64"), "1.2"))
        self.assertEqual([(build, ["755"] * 4) for build in ("reference", "x86_64", "aarch64")], self.seen)

    def test_an_engine_that_doesnt_start_leaves_no_record(self):
        for broken in ("reference", "x86_64", "aarch64"):
            for version in ("unknown", "1.1"):
                with self.subTest(broken, version=version), self.assertRaisesRegex(SystemExit, f"{broken}: .*{version}, not 1.2"):
                    self.results({**dict.fromkeys(("reference", "x86_64", "aarch64"), "1.2"), broken: version})
                self.assertFalse((self.root / "state").exists())

    def test_the_first_plate_is_in_no_suite_and_sliced_like_the_others(self):
        with mock.patch.object(sys, "path", [str(HERE.parents[1] / "equivalence"), *sys.path]):
            from pandy_equiv import cases, runners
            sliced = []
            with mock.patch.object(comparing, "ROOT", self.root), mock.patch.object(cases, "resolved_profiles", return_value={}), \
                    mock.patch.object(cases, "materialise", side_effect=lambda case, folder: [case["id"]]), \
                    mock.patch.object(runners.Reference, "run", lambda *a, **k: sliced.append(("official", a[2], k))), \
                    mock.patch.object(runners.Engine, "run", lambda engine, *a, **k: sliced.append((engine.name, a[1], k))):
                self.assertEqual(["unknown"] * 3, [comparing.slices_as(build) for build in ("reference", "x86_64", "aarch64")])
                suites = {c["id"] for c in cases.smoke() + cases.smoke_stable()}
        self.assertEqual(["official", "engine-x86_64", "engine-aarch64-qemu"], [name for name, *_ in sliced])
        self.assertFalse(suites & {args[0] for _, args, _ in sliced})
        self.assertEqual([{}] * 3, [k for *_, k in sliced])

    def test_the_phone_test_builds_readable_files_too(self):
        before = os.umask(0o077)
        try:
            with mock.patch.multiple(on_phone, build=mock.Mock(), must=lambda *_: Path(self.root, "made").mkdir(exist_ok=True)):
                on_phone.build_test_app()
        finally:
            os.umask(before)
        self.assertEqual(0o755, (self.root / "made").stat().st_mode & 0o777)

    def test_unsafe_gcode_is_no_mere_difference(self):
        self.assertEqual("failed", self.comparisons({"a": lambda n: n > 0}, unsafe=["a"])[0]["a"])

    def test_unsafe_is_what_the_official_gcode_is_not(self):
        row, image = {"id": "a"}, "x"
        official = self.root / "build/equiv/reference" / hashlib.sha256(b"x").hexdigest()[:16] / "a/run0"
        for folder, heat in ((official, 200), (self.root / "ok/candidate/a", 210), (self.root / "hot/candidate/a", 400)):
            folder.mkdir(parents=True)
            with zipfile.ZipFile(folder / "out.gcode.3mf", "w") as z:
                z.writestr("Metadata/plate_1.gcode", f"G28\n; CHANGE_LAYER\nM104 S{heat}\n")
        with mock.patch.object(comparing, "ROOT", self.root), mock.patch.object(sys, "path", [str(HERE.parents[1] / "equivalence"), *sys.path]):
            self.assertFalse(comparing.unsafe(self.root / "ok", row, image), "levelling is missing in both")
            self.assertTrue(comparing.unsafe(self.root / "hot", row, image))
            # A case with seeds: official run k is seed k's, and any of them can be the unsafe one.
            for k, folder in enumerate(("", "seed2", "seed3")):
                if k:
                    shutil.copytree(official, official.with_name(f"run{k}"))
                    shutil.copytree(self.root / "ok/candidate/a", self.root / f"copy{k}")
                    shutil.move(self.root / f"copy{k}", self.root / "ok/candidate/a" / folder)
            row["seeds"] = [1, 2, 3]
            self.assertFalse(comparing.unsafe(self.root / "ok", row, image))
            shutil.copy2(self.root / "hot/candidate/a/out.gcode.3mf", self.root / "ok/candidate/a/seed3/out.gcode.3mf")
            self.assertTrue(comparing.unsafe(self.root / "ok", row, image), "only the last seed's is too hot")

    def test_no_gcode_has_no_version(self):
        broken = self.root / "broken.3mf"
        broken.write_text("x")
        self.assertEqual(["unknown"] * 2, [comparing.generator(self.root / "missing.3mf"), comparing.generator(broken)])

    def test_the_engine_is_compared_as_the_app_ships_it(self):
        strip = self.root / "ndk/{}/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-strip"
        for version in ("9.1.2", "27.0.1"):
            tool = Path(str(strip).format(version))
            tool.parent.mkdir(parents=True)
            tool.write_text(f'#!/bin/sh\necho {version} > "$3"\n')
            tool.chmod(0o755)
        with mock.patch.dict("os.environ", ANDROID_HOME=str(self.root)):
            self.assertEqual(hashlib.sha256(b"27.0.1\n").hexdigest(), comparing.shipped(self.root / "engine"))

    def test_one_failure_outweighs_every_match(self):
        self.assertEqual("failed", comparing.result_of({"same": 9, "differs": 0, "failed": 1}))


class MakerTest(unittest.TestCase):
    """What decides a result stays in the files whose hash the records carry."""
    SAMPLE = '''"""About it."""
import os  # a comment


def f(a, b=2):
    """What it does."""
    text = f"{a!r:>{b}} {{b}} {f'{b}' + 'é'}" f"""x {a}
  # no comment
"""
    if a:
        return [text, r"\\d", b"x", os.sep]
'''

    def test_the_hash_is_the_same_in_every_python(self):
        """x1, the tests here and the gate on GitHub run different versions of it."""
        self.assertEqual(["import", "os", "NEWLINE", "def", "f", "(", "a", ",", "b", "=", "2", ")", ":", "NEWLINE", "INDENT"], gate.words(self.SAMPLE)[:15])
        self.assertEqual("3f52cd36285203103c49680e98679d1e8f8d705efab6fa8b519a27bb0b23623f", gate.maker("parity", lambda _: self.SAMPLE))

    def test_only_what_the_code_does_counts(self):
        same = (("  # a comment", "  # another"), ('"""About it."""', '"""About\nsomething else."""'), ('    """What it does."""\n', ""), ("\n\n\ndef", "\n# more\n\ndef"), ("(a, b=2)", "(a,\n      b = 2)"))
        other = (("b=2", "b=3"), ("# no comment", "# one"), ("{b}} {{b}}", "{b}}  {{b}}"), ("        return", "    return"), ("'é'", "'e'"), ("{a!r", "{a!s"), ('b"x"', 'b"y"'), ("if a:", "if not a:"))
        for changes, check in ((same, self.assertEqual), (other, self.assertNotEqual)):
            for old, new in changes:
                with self.subTest(old, new=new):
                    self.assertIn(old, self.SAMPLE)
                    check(gate.words(self.SAMPLE), gate.words(self.SAMPLE.replace(old, new)))

    def test_nothing_that_decides_is_elsewhere(self):
        """Neither file may use another one of this folder than those that count, and of gate.py only what the gate itself
        looks up again, or numbers it checks. To add a name here is to say that it decides nothing."""
        allowed = {"parity": {"BAMBU_REF_RUNS", "BAMBU_RUNS", "STABLE_RUNS", "engine_digest", "engine_versions", "git"},
                   "phone": {"BAMBU_REF_RUNS", "BAMBU_RUNS", "STABLE_RUNS", "engine_digest", "engine_versions", "git", "ENGINES", "PHONE_CHECKS", "apk_catalog", "apk_files", "catalog_digest"}}
        here = {p.stem for p in HERE.glob("*.py")}
        for kind, paths in gate.MAKERS.items():
            used, imported = set(), set()
            for path in paths:
                tree = ast.parse((HERE.parents[1] / path).read_text())
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        self.assertFalse([a.name for a in node.names if a.asname], "under its own name, so that this test sees it")
                        imported |= {a.name for a in node.names}
                    elif isinstance(node, ast.ImportFrom):
                        imported.add(node.module)
                        self.assertNotEqual("gate", node.module)
                    elif isinstance(node, ast.Name) and node.id in ("importlib", "__import__", "exec", "eval"):
                        self.fail(f"{path} uses {node.id}")
                    elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "gate":
                        used.add(node.attr)
            with self.subTest(kind):
                self.assertEqual({"gate"}, (imported & here) - {Path(p).stem for p in paths})
                self.assertEqual(allowed[kind], used)
                self.assertNotIn("evidence.py", [Path(p).name for p in paths])

    def test_evidence_decides_nothing(self):
        """It runs no engine, build or phone itself: subprocess and run() are for git, GitHub and the reviewers."""
        tree = ast.parse((HERE / "evidence.py").read_text())
        for f in tree.body:
            if isinstance(f, ast.FunctionDef) and f.name in ("phone", "parity", "catalog"):
                calls = {ast.unparse(c.func) for c in ast.walk(f) if isinstance(c, ast.Call)}
                self.assertFalse([c for c in calls if c.split(".")[0] in ("subprocess", "run", "must")], f.name)


class RecordTest(unittest.TestCase):
    def test_a_comparison_is_posted_as_it_was_found(self):
        found = {"engine_version": "1", "cases": {"a": "same"}}
        posted, asked = [], []
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(evidence, checkout_of=lambda _: {"head": {"sha": "c"}}, clean_head=lambda: "c", STATE=Path(tmp), post=lambda _, record, *__: posted.append(record)), \
                mock.patch.multiple(gate, app_digest=lambda _: "app", engine_versions=lambda _: {"orca": "1"}, known_differences=lambda *_: {}), \
                mock.patch.object(comparing, "results", side_effect=lambda *a: asked.append(a) or found), self.assertRaises(SystemExit):
            evidence.parity(mock.Mock(number=1, engine="orca"))
        made_by = gate.maker("parity", lambda path: (HERE.parents[1] / path).read_text())
        self.assertEqual([{"kind": "parity", "commit": "c", "app": "app", "engine": "orca", "made_by": made_by, **found}], posted)
        self.assertEqual([("orca", "c", made_by)], asked)


class ApkTest(unittest.TestCase):
    CERTS = f"Signer #1 certificate SHA-256 digest: {release.CERTIFICATE}\n"
    BADGING = f"package: name='{release.PACKAGE}' versionCode='7' versionName='0.1.6' compileSdkVersion='37'\n"

    def problems(self, certs=CERTS, badging=BADGING, files={"lib": "1"}, tested=({"lib": "1"}, {"lib": "1"})):
        return release.apk_problems(certs, badging, files, list(tested), 7, "0.1.6")

    def test_only_the_tested_release_passes(self):
        self.assertEqual([], self.problems())
        for change in ({"certs": ""}, {"certs": self.CERTS.replace("3", "4")}, {"certs": self.CERTS + self.CERTS.replace("3", "4")},
                       {"badging": self.BADGING.replace("'7'", "'6'")}, {"badging": self.BADGING.replace("slicer'", "slicer.testbed'")},
                       {"badging": self.BADGING + "application-debuggable\n"}, {"files": {"lib": "2"}}, {"files": {}}, {"tested": ()},
                       {"tested": ({"lib": "1"}, {"lib": "2"})}):
            with self.subTest(change):
                self.assertTrue(self.problems(**change))

    def test_files_and_catalog_of_an_apk(self):
        with tempfile.TemporaryDirectory() as tmp:
            apk = Path(tmp) / "a.apk"
            layout = json.dumps({"process": [{"groups": [{"options": ["wall_loops"]}]}], "filament": []})
            with zipfile.ZipFile(apk, "w") as z:
                for archive, profiles in (("engine-resources", "resources/profiles/BBL.json"), ("orca-resources", "pandy/editor/profiles/BBL.json")):
                    inner = Path(tmp) / "inner.zip"
                    with zipfile.ZipFile(inner, "w") as i:
                        i.writestr(profiles, '{"machine_list": [{"name": "X1", "sub_path": "machine/X1.json"}, {"name": "base", "sub_path": "machine/base.json"}]}')
                        i.writestr(profiles.replace(".json", "/machine/X1.json"), '{"instantiation": "true"}')
                        i.writestr(profiles.replace(".json", "/machine/base.json"), '{"instantiation": "false"}')
                        i.writestr("pandy/layout.json", layout)
                    z.write(inner, f"assets/{archive}.zip")
                z.writestr("lib/arm64-v8a/a.so", "x")
                z.writestr("assets/dexopt/baseline.prof", "x")
                z.writestr("classes.dex", "x")
            self.assertEqual({"assets/engine-resources.zip", "assets/orca-resources.zip", "lib/arm64-v8a/a.so"}, set(gate.apk_files(apk)))
            self.assertEqual(["printer X1", "process setting wall_loops"], gate.apk_catalog(apk)["orca"])

    def test_an_unchanged_app_keeps_its_evidence(self):
        pull = lambda sha: [{"merge_commit_sha": sha, "merged_at": "x", "base": {"ref": "main"}, "number": int(sha)}]
        with mock.patch.multiple(gate, git=lambda *a: b"4\n3\n2\n1\n", app_digest=lambda sha: "old" if sha in "21" else "new",
                                 api=lambda path: pull(path.split("/")[-2]), pages=lambda path: [path.split("/")[-2]]):
            self.assertEqual(["4", "3"], release.earlier_evidence("v1", "new"))
            self.assertEqual([], release.earlier_evidence("v1", "newer"))

    def test_only_the_checked_apk_is_published(self):
        good = {"draft": False, "html_url": "u", "assets": [{"name": release.ASSET, "digest": "sha256:s"}]}
        other = good | {"assets": [{"name": release.ASSET, "digest": "sha256:t"}]}
        wrong = (other, good | {"assets": []}, good | {"assets": [{"name": release.ASSET}]}, good | {"assets": good["assets"] * 2}, good | {"assets": [{"name": "x.apk", "digest": "sha256:s"}]})
        draft, back = good | {"draft": True}, ["draft=false", "draft=true"]
        # What GitHub says to: a look before, publishing, a look after (only if publishing failed), making it a draft again. None: no answer.
        for before, publish, look, again, sent, message in (
                (good, good, None, None, back[:1], None), *((w, good, None, None, [], "isn't the one") for w in wrong), (good, draft, None, None, back[:1], "still a draft"),
                *((good, w, None, draft, back, "still a draft") for w in wrong), (good, other, None, None, back, "look at v1"),
                (good, None, good, None, back[:1], None), (good, None, draft, None, back[:1], "still a draft"), (good, None, other, draft, back, "still a draft"),
                (good, None, None, None, back[:1], "look at v1")):
            changes = []

            def api(_, *args):
                if args:
                    changes.append(args[3])
                said = {"draft=false": publish, "draft=true": again}[args[3]] if args else look if changes else before
                if said is None:
                    raise gate.Refused("no answer")
                return said

            with self.subTest(before=before, publish=publish, look=look, again=again), mock.patch.object(gate, "api", side_effect=api):
                if message is None:
                    self.assertEqual("u", release.undraft("r", "c", "v1", "s"))
                else:
                    with self.assertRaisesRegex(gate.Refused, message):
                        release.undraft("r", "c", "v1", "s")
                self.assertEqual(sent, changes)

    def test_the_last_release_is_one_the_workflow_checked(self):
        self.assertRegex(release.FIRST[1], "^[0-9a-f]{64}$")
        status = {"context": release.CHECKED, "state": "success", "creator": {"login": "github-actions[bot]"}, "description": "s"}
        for tag, digest, statuses, fine in (("v2", "s", [status], True), ("v2", "s", [{**status, "description": "older"}, status], True), ("v2", "t", [status], False), ("v2", "s", [], False),
                                            ("v2", "s", [{**status, "creator": {"login": "someone"}}], False), ("v2", "s", [{**status, "context": "x"}], False), ("v2", "s", [{**status, "state": "failure"}], False),
                                            (release.FIRST[0], release.FIRST[1], [], True), (release.FIRST[0], "s", [status], False), ("v0.1.5", release.FIRST[1], [], False)):
            said = {"tag_name": tag, "assets": [{"name": release.ASSET, "digest": f"sha256:{digest}"}]}
            with self.subTest(tag, digest=digest, statuses=statuses), mock.patch.multiple(gate, api=lambda _: said, pages=lambda _: statuses, git=lambda *_: b"c"):
                if fine:
                    self.assertEqual(tag, release.last_release())
                else:
                    with self.assertRaises(gate.Refused):
                        release.last_release()

    def test_missing_protection_is_noticed(self):
        checks = [{"context": c, "integration_id": release.ACTIONS_APP} for c in ("merge-gate", "unit-tests")]
        rules = [{"type": "pull_request", "parameters": {"required_review_thread_resolution": True}}, {"type": "required_status_checks", "parameters": {"required_status_checks": checks, "strict_required_status_checks_policy": True}}]
        self.assertEqual([], release.protection_problems(rules))
        self.assertTrue(release.protection_problems(rules[:1]))
        self.assertTrue(release.protection_problems(rules[1:]))
        self.assertTrue(release.protection_problems([{"type": "pull_request", "parameters": {}}, rules[1]]))
        for spoil in ([checks[0]], [checks[1]], [{**c, "integration_id": None} for c in checks]):
            self.assertTrue(release.protection_problems([rules[0], {**rules[1], "parameters": {**rules[1]["parameters"], "required_status_checks": spoil}}]))

    def test_a_merge_that_skipped_a_check_is_noticed(self):
        verdict = {"context": "merge-gate", "creator": {"login": "github-actions[bot]"}, "state": "success"}
        tests = {"name": "unit-tests", "app": {"id": release.ACTIONS_APP}, "started_at": "1", "conclusion": "success"}
        self.assertEqual([], release.not_passed([verdict, {**verdict, "state": "failure"}], [{**tests, "started_at": "0", "conclusion": "failure"}, tests]))
        for spoiled in ([], [{**verdict, "state": "failure"}, verdict], [{**verdict, "creator": {"login": "someone"}}]):
            self.assertEqual(["merge-gate"], release.not_passed(spoiled, [tests]))
        for spoiled in ([], [tests, {**tests, "started_at": "2", "conclusion": "failure"}], [{**tests, "app": {"id": 1}}], [{**tests, "conclusion": None}]):
            self.assertEqual(["unit-tests"], release.not_passed([verdict], spoiled))


class GuardTest(unittest.TestCase):
    REPO = "gccammelli/pandy-slicer-plugin"

    def blocked(self, command, cwd="/tmp"):
        event = json.dumps({"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}})
        return subprocess.run([sys.executable, str(HERE / "guard.py")], input=event, text=True, capture_output=True).returncode == 2

    def test_ways_around_the_gate_are_stopped(self):
        for command in (f"gh api -X PUT repos/{self.REPO}/rulesets/30230680 --input x.json", f"gh api --method DELETE repos/{self.REPO}/rulesets/1",
                        f"gh api repos/{self.REPO}/rulesets -f name=x", f"gh api repos/{self.REPO}/rulesets/1 --input x",
                        f"gh workflow disable merge-gate.yml --repo {self.REPO}", f"gh release create v0.1.6 a.apk --repo {self.REPO}",
                        f"gh release edit v0.1.6 --draft=false -R {self.REPO}", f"gh pr merge 5 --admin --squash -R {self.REPO}",
                        f"gh api repos/{self.REPO}/releases -ftag_name=v0.1.6", f"gh pr review 7 --approve -R {self.REPO}",
                        f"gh api repos/{self.REPO}/pulls/7/reviews -f event=APPROVE", f"gh api repos/{self.REPO}/issues/4/labels -f labels[]=maintainer-approved",
                        f"gh pr edit 4 --remove-label x --add-label maintainer-approved -R {self.REPO}",
                        f"gh release edit v0.1.6 --draft=False -R {self.REPO}", f"gh release create v0.1.6 --draft=0 -R {self.REPO}",
                        f"gh api -X PATCH repos/{self.REPO}/releases/1 -F draft=false", f"gh api repos/{self.REPO}/git/refs -f ref=refs/tags/v0.1.6",
                        "cd pandy-slicer-plugin && git push origin +v0.1.6", "cd pandy-slicer-plugin && git push origin 'v0.1.6'",
                        "cd pandy-slicer-plugin && git push origin v0.1.6", "cd ~/projects/pandy-slicer-plugin && gh pr edit 4 --add-label maintainer-approved",
                        f"gh pr edit 4 -R {self.REPO} --body 'Fixes a crash; adds a test' --add-label maintainer-approved-1a2b3c4d",
                        f"gh api repos/{self.REPO}/pulls/7/reviews --input review.json", f"gh api -X POST repos/{self.REPO}/issues/4/labels --input x", f"gh api -X PATCH repos/{self.REPO}/issues/4 --input x", f"gh release create v0.1.6 --draft -R {self.REPO}",
                        f"gh api graphql -f query='mutation {{ addPullRequestReview(input: {{event: APPROVE}}) }}' # {self.REPO}", f"gh pr create --label maintainer-approved-1a -R {self.REPO}",
                        f"gh release edit v0.1.6 --draft=false -R {self.REPO} --notes 'Use --draft for previews'", f'gh release create v0.1.6 -R {self.REPO} --notes "Use --draft for previews"',
                        f"gh api -X POST repos/{self.REPO}/pulls/5/reviews/123/events --input e.json", "cd pandy-slicer-plugin && gh api graphql --input m.json",
                        f"gh api --method=PUT repos/{self.REPO}/rulesets/1 --input x", f"gh api -XDELETE repos/{self.REPO}/git/refs/tags/v0.1.6", f"echo x | gh api repos/{self.REPO}/releases --input -",
                        f'V="$(gh release create v0.1.6 -R {self.REPO})"', f"for i in 1; do gh pr review 7 -a -R {self.REPO}; done", "(cd pandy-slicer-plugin && git push --tags)",
                        f"git commit -m \"don't\" && gh pr review 7 --approve -R {self.REPO}", f"cat <<E\nit isn't\nE\ngh pr review 7 --approve -R {self.REPO}",
                        f'gh pr merge 5 -R {self.REPO} --body "one\ntwo \\"three\\"; four" --admin', f"bash -c 'cd /tmp; gh pr merge 5 --admin -R {self.REPO}'"):
            with self.subTest(command):
                self.assertTrue(self.blocked(command))

    def test_a_checkout_is_known_by_its_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, repo in (("ours", self.REPO), ("our own", self.REPO), ('our"own', self.REPO), ("our\\own", self.REPO), ("other", "gccammelli/pandy"), ("other one", "gccammelli/pandy")):
                subprocess.run(["git", "init", "-q", f"{tmp}/{name}"], check=True)
                subprocess.run(["git", "-C", f"{tmp}/{name}", "remote", "add", "origin", f"https://github.com/{repo}.git"], check=True)
            for push in ("git push origin v0.1.6", "git -c credential.helper= push -q origin HEAD:main v0.1.6", "git push origin HEAD:refs/tags/v0.1.6",
                         "git push \\\n origin v0.1.6", "git push --follow-tags"):
                with self.subTest(push):
                    self.assertTrue(self.blocked(push, f"{tmp}/ours"))
                    self.assertFalse(self.blocked(push, f"{tmp}/other"))
                    self.assertTrue(self.blocked(f"cd {tmp}/ours && {push}"))
                    self.assertTrue(self.blocked(f"(cd {tmp}/other && ls); {push}", f"{tmp}/ours"))
                    self.assertFalse(self.blocked(f"cd ../other && {push}", f"{tmp}/other one"))
            self.assertTrue(self.blocked(f"git -C {tmp}/ours push origin v0.1.6"))
            for ours, other in ((f"'{tmp}/our own'", f"'{tmp}/other one'"), (f'"{tmp}/our own"', f'"{tmp}/other one"'), (f"{tmp}/our\\ own", f"{tmp}/other\\ one"), (f"{tmp}/'our own'", f"{tmp}/'other one'"),
                                (f"'{tmp}/our\"own'", f"'{tmp}/other one'"), (f"'{tmp}/our\\own'", f"'{tmp}/other one'")):
                with self.subTest(ours):
                    self.assertTrue(self.blocked(f"cd {ours} && gh pr review 5 --approve"))
                    self.assertTrue(self.blocked(f"git -C {ours} push origin v0.1.6"))
                    self.assertFalse(self.blocked(f"cd {other} && gh pr review 5 --approve"))
                    self.assertFalse(self.blocked(f"git -C {other} push origin v0.1.6"))
            approve, api = "gh pr review 7 --approve", "repos/{owner}/{repo}"
            for command in (f"{approve} -R gccammelli/PANDY-SLICER-PLUGIN", "gh pr review 7 --body --title --approve", "gh api -X PUT repos/gccammelli/Pandy-Slicer-Plugin/rulesets/1 --input x",
                            f"{approve} --body 'Matches gccammelli/pandy'", f"{approve} --body '-R gccammelli/pandy'", f"{approve} -b -Rgccammelli/pandy", f"(cd {tmp}/other && printf ok); {approve}",
                            f"cd {tmp}/other; cd ../ours; {approve}", f"bash -c 'cd {tmp}/ours && {approve}'", f'cd "$FOLDER" && {approve}', f"cd {tmp}/other && ls; {approve}", f"gh pr view 7 -R gccammelli/pandy && {approve}",
                            f"git -C {tmp}/other fetch; {approve}", f"gh api --method PUT '{api}/environments/release' -F deployment_branch_policy=null",
                            f"gh api -X DELETE {api}/environments/release/deployment-branch-policies/1", "gh api graphql -F query=@approval.graphql", "gh api graphql --field query=@-",
                            "gh api graphql -f query='mutation($body: PullRequestReviewEvent!) { addPullRequestReview(input: {event: $body}) { clientMutationId } }' -F body=@event.txt",
                            f"gh api {api}/pulls/7/reviews -F event=@event.txt", f"gh api {api}/issues/7/labels -F labels[]=@labels.txt", "gh api graphql -f query='mutation { deleteRepositoryRuleset(input: {}) { id } }'",
                            "gh secret set RELEASE_KEY --env release", "gh repo edit --enable-merge-commit", "gh release upload v0.1.7 a.apk --clobber", "gh release new v0.1.8 a.apk", "gh pr merge 5 --admin=true",
                            "git push origin tag v0.1.8", "git push --mirror", "git push origin tags/v0.1.7", "git push origin --delete tags/v0.1.6", "git push origin 'refs/*:refs/*'", "git -c push.followTags=true push origin main",
                            "gh api https://api.github.com/graphql -f query='mutation { addPullRequestReview(input: {event: APPROVE}) { id } }'", "gh api https://api.github.com/graphql -F query=@approve.graphql",
                            "gh api graphql -f query='mutation { addLabelsToLabelable(input: {labelIds: [1]}) { id } }'", "gh api -X PATCH https://api.github.com/repos/{owner}/{repo} -F allow_merge_commit=true",
                            f"gh api -X PATCH https://api.github.com/repos/{self.REPO}/ -F allow_merge_commit=true", f"gh api {api}/issues/4/labels/ --input labels.json",
                            "gh release delete v0.1.6 --cleanup-tag -y", "gh release delete-asset v0.1.6 a.apk -y", "gh release edit v0.1.6 --tag v0.1.7", "gh pr create -fl maintainer-approved-1a", "gh repo deploy-key add key.pub"):
                with self.subTest(command):
                    self.assertTrue(self.blocked(command, f"{tmp}/ours"))
            for command in ("gh pr review 5 --comment --body --approve", f"{approve} -R someone/fork", f"{approve} --repo=gccammelli/pandy --body 'as in pandy-slicer-plugin'", "gh -R gccammelli/pandy pr review 7 --approve", "gh api -X PUT repos/gccammelli/pandy/environments/release -F wait_timer=1",
                            "gh pr view 5", "gh pr checks 5", "gh pr create --title 'Approve faster' --body-file x.md", "gh pr review 5 --comment --body x", f"gh api '{api}/environments/release'", f"gh api -X GET {api}/environments -F per_page=5",
                            f"gh api {api}/issues/5/comments -F body=@answer.md", f"gh api -X PATCH {api}/pulls/5 -F body=@text.md", "gh api graphql -F number=5 -f query='query($number: Int!) { repository(name: \"x\") { id } }'",
                            "gh api graphql -f query='mutation { resolveReviewThread(input: {threadId: \"x\"}) { thread { id } } }'", "git commit -m 'Stop gh pr review --approve and git push --tags'", "git commit -m 'maintainer-approved labels name what goes'",
                            "gh repo deploy-key list", f"gh api {api}/pulls/5/reviews -f event=COMMENT -F body=@review.md", f"gh api -X PATCH {api}/issues/5 -F body=@body.md", "gh pr review 5 --comment --body '--approve is reserved'",
                            "gh pr review 5 --request-changes -b '-actually no'", "gh api graphql -f query='mutation { addComment(input: {body: \"Label and Environment look right\"}) { id } }'",
                            "gh api graphql -f query='mutation { removeLabelsFromLabelable(input: {labelIds: [1]}) { id } }'", f"gh api -X PATCH {api}/issues/comments/12 -f body='Needs the maintainer-approved label'",
                            "gh release delete v0.1.8 -y", "git push origin v2-work:refs/heads/v2-work", "git push origin v2-work:main",
                            "git push origin ci/merge-gate", "git push origin HEAD:refs/heads/v1-work", "git fetch origin refs/tags/v0.1.7", "git tag --list"):
                with self.subTest(command):
                    self.assertFalse(self.blocked(command, f"{tmp}/ours"))
            for command in (approve, "git push origin v1.6.0", f"cd ../other && {approve}", "gh secret set X"):
                with self.subTest(command):
                    self.assertFalse(self.blocked(command, f"{tmp}/other"))

    def test_ordinary_work_is_not(self):
        for command in (f"gh api repos/{self.REPO}/rulesets/30230680", f"gh pr merge 5 --squash -R {self.REPO}", "cd pandy && git push origin v1.6.0",
                        f"gh release view v0.1.5 --repo {self.REPO}",
                        f"gh workflow run release.yml --repo {self.REPO} -f version=0.1.6", "gh api -X PUT repos/gccammelli/pandy/rulesets/1", f"gh release edit v0.1.6 --draft=true -R {self.REPO}", f"gh api repos/{self.REPO}/issues/4/comments --input x",
                        f"gh api -X GET repos/{self.REPO}/issues -f per_page=100 -f labels=maintainer-approved-1a", f"gh api repos/{self.REPO}/issues/4/comments -f body='about the maintainer-approved label'",
                        f"gh release edit v0.1.6 --draft=true -R {self.REPO} --notes 'Document --draft=false behaviour'", f"gh pr comment 5 -R {self.REPO} --body 'run gh pr review 7 --approve; then git push --tags'",
                        "gh api graphql -f query='query { repository(name: \"pandy-slicer-plugin\") { label(name: \"maintainer-approved-1a\") { id } } }'", f"gh api repos/{self.REPO}/releases/latest",
                        f"gh pr edit 4 --remove-label maintainer-approved -R {self.REPO}", f"gh pr list --label maintainer-approved-1a -R {self.REPO}",
                        f"gh api repos/{self.REPO}/issues/4/labels --jq '.[] | select(.name | startswith(\"maintainer-approved\"))'", f"gh api repos/{self.REPO}/pulls/7/reviews", f"gh api -X DELETE repos/{self.REPO}/issues/4/labels/maintainer-approved", "ls"):
            with self.subTest(command):
                self.assertFalse(self.blocked(command))


if __name__ == "__main__":
    unittest.main()
