"""The gate must refuse whenever something is missing: one complete case, then each piece taken away or spoiled."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate

HEAD, OLD = "a" * 40, "b" * 40
VERSIONS = {"bambu": "02.09.02.65", "orca": "2.5.5"}
NEED = {"reviews": True, "phone": ["bambu", "orca"], "parity": ["bambu", "orca"], "removed": [], "known": {"bambu": {}, "orca": {}},
        "catalog": {"bambu": "cb", "orca": "co"}, "made_by": {"phone": "mp", "parity": "mc"}}
ENGINES = {"bambu": "bi", "orca": "oi"}
PR = {"head": {"sha": HEAD, "repo": {"full_name": "o/r"}}, "base": {"repo": {"full_name": "o/r"}}, "user": {"login": gate.MAINTAINER},
      "labels": [], "draft": False}
CHECK = {"name": "CodeRabbit", "app": {"slug": "coderabbitai"}, "head_sha": HEAD, "started_at": "1", "status": "completed",
         "conclusion": "success", "output": {"summary": "Result: Success - Review completed"}}
RABBIT = {"id": 1, "created_at": "1", "user": {"login": "coderabbitai[bot]"},
          "body": f'<!-- final_review_risk_coverage:{{"coveredCommitId":"{HEAD}","kind":"reviewed"}} -->'}


def phone(engine):
    runs = [{"check": c, "case": n, "passed": True, "md5_verified": True, "safety_problems": [], "identical": True}
            for c, n in gate.PHONE_CHECKS[engine]]
    return {"kind": "phone", "commit": HEAD, "app": "app", "engine": engine, "engine_version": VERSIONS[engine], "apk_files": dict.fromkeys(gate.LIBRARIES.values(), "1"),
            "catalog_sha256": NEED["catalog"][engine], "runs": runs, "made_by": "mp"}


def parity(engine):
    return {"kind": "parity", "made_by": "mc", "commit": OLD, "app": "older", "engine": engine, "engine_version": VERSIONS[engine],
            "engine_inputs": ENGINES[engine], "eigen": True, "arm_sha256": "1", "arm_runs": 5, "arm": {f"case{i}": "same" for i in range(gate.MIN_ARM_CASES[engine])}, "runs": 10, "ref_runs": 20,
            "stable_runs": 5, "stable": {f"case{i}": "same" for i in range(gate.MIN_STABLE_CASES)}, "cases": {f"case{i}": "same" for i in range(gate.MIN_PARITY_CASES[engine])},
            # Only Bambu Studio has a case that doesn't repeat: Orca's records carry neither field.
            **({"arm_default_runs": 10, "arm_default": {"varying": "same"}} if engine == "bambu" else {})}


def review(model, passed=True, commit=HEAD, said="1", judged=()):
    return {"kind": "review", "commit": commit, "app": "app", "model": model, "passed": passed, "transcript_sha256": said, "judged": list(judged)}


GOOD = [phone("bambu"), phone("orca"), parity("bambu"), parity("orca"), review("one"), review("two")]


def comment(record, i, author=gate.MAINTAINER):
    return {"id": i, "created_at": f"{i:03}", "user": {"login": author}, "body": f"{gate.MARKER}\n```json\n{json.dumps(record)}\n```"}


def judge(found=GOOD, need=NEED, pr=PR, checks=(CHECK,), others=(RABBIT,), author=gate.MAINTAINER, reviews=()):
    comments = [*others, *(comment(r, i + 2, author) for i, r in enumerate(found))]
    return gate.judge(pr, need, VERSIONS, "app", ENGINES, comments, list(checks), list(reviews))


class VerdictTest(unittest.TestCase):
    def test_only_open_pull_requests_into_main_get_one(self):
        for state, base, posted in (("open", "main", True), ("closed", "main", False), ("open", "ci/other", False)):
            calls = []

            def api(path, *args):
                calls.append(path)
                return {"state": state, "base": {"ref": base}}

            with self.subTest(state, base=base), mock.patch.dict(os.environ, GITHUB_REPOSITORY="o/r", GATE_POST="1", GATE_RUN_URL="u"), mock.patch.object(sys, "argv", ["gate.py", "5"]), \
                    mock.patch.multiple(gate, api=api, evaluate=lambda *_: (HEAD, {}, [])):
                gate.main()
                self.assertEqual(posted, f"repos/o/r/statuses/{HEAD}" in calls)


    def test_two_pull_requests_with_one_commit_get_no_success(self):
        for number, sha, refused in ((5, HEAD, False), (6, OLD, False), (6, HEAD, True)):
            with self.subTest(number, sha=sha), mock.patch.multiple(gate, api=lambda _: PR | {"base": {"ref": "main"}}, pages=lambda *_: [{"number": number, "head": {"sha": sha}}],
                                                                    git=mock.Mock(side_effect=ValueError("went on"))), self.assertRaises(gate.Refused if refused else ValueError):
                gate.evaluate("o/r", 5)


class JudgeTest(unittest.TestCase):
    def test_complete_evidence_passes(self):
        self.assertEqual([], judge())

    def test_every_record_is_needed(self):
        for i, record in enumerate(GOOD):
            with self.subTest(record["kind"], who=record.get("engine") or record.get("model")):
                self.assertTrue(judge(GOOD[:i] + GOOD[i + 1:]))

    def test_every_phone_check_is_needed_and_must_pass(self):
        for engine in gate.ENGINES:
            for i, run in enumerate(phone(engine)["runs"]):
                for change in ("missing", "failed"):
                    with self.subTest(engine=engine, run=run["check"], change=change):
                        record = phone(engine)
                        if change == "missing":
                            del record["runs"][i]
                        else:
                            record["runs"][i]["passed"] = False
                        self.assertTrue(judge([*GOOD, record]))

    def test_unverified_slices_are_refused(self):
        for field, value in (("md5_verified", False), ("safety_problems", ["x"]), ("identical", False)):
            record = phone("orca")
            for run in record["runs"]:
                run[field] = value
            self.assertTrue(judge([*GOOD, record]), field)

    def test_wrong_engine_version_or_other_build_is_refused(self):
        for make in (phone, parity):
            self.assertTrue(judge([*GOOD, {**make("orca"), "engine_version": "2.5.0"}]))
        self.assertTrue(judge([*GOOD, {**phone("orca"), "apk_files": {"lib": "2"}}]))
        self.assertTrue(judge([*GOOD, {**phone("orca"), "catalog_sha256": "older"}]))
        self.assertTrue(judge(need={**NEED, "catalog": {}}))
        self.assertTrue(judge([{**r, "app": "other"} if r["kind"] == "phone" else r for r in GOOD]))
        self.assertTrue(judge([{**r, "engine_inputs": "other"} if r["kind"] == "parity" else r for r in GOOD]))

    def test_a_record_made_by_other_code_is_refused(self):
        for make in (phone, parity):
            for engine in gate.ENGINES:
                for by in ("older", None):
                    with self.subTest(make.__name__, engine=engine, by=by):
                        (problem,) = judge([*GOOD, {**make(engine), "made_by": by}])
                        self.assertIn(f"{make.__name__} record of {engine} was made by another version", problem)
        self.assertEqual([], judge([{**phone("orca"), "made_by": "older"}, *GOOD]), "done again since")
        self.assertTrue(judge(need={**NEED, "made_by": {"phone": None, "parity": "mc"}}), "a commit without the files")
        self.assertTrue(judge([{**r, "made_by": None} for r in GOOD], {**NEED, "made_by": {"phone": None, "parity": None}}))

    def test_differences_need_a_listed_reason(self):
        found = [*GOOD, {**parity("bambu"), "cases": {**parity("bambu")["cases"], "vase": "differs"}}]
        self.assertTrue(judge(found))
        self.assertEqual([], judge(found, {**NEED, "known": {"bambu": {"vase": "reason"}}}))
        broken = [*GOOD, {**parity("bambu"), "cases": {**parity("bambu")["cases"], "vase": "failed"}}]
        self.assertTrue(judge(broken, {**NEED, "known": {"bambu": {"vase": "reason"}}}), "only a G-code difference can be excused")
        for cases in ({}, {"cube": "same"}):
            self.assertTrue(judge([*GOOD, {**parity("bambu"), "cases": cases}]))
        self.assertTrue(judge([*GOOD, {**parity("orca"), "eigen": False}]))
        self.assertTrue(judge([*GOOD, {**parity("bambu"), "runs": 1}]))
        self.assertTrue(judge([*GOOD, {**parity("bambu"), "ref_runs": 5}]))
        excused = {**NEED, "known": {"bambu": {"case1": "reason"}}}
        for change in ({"stable_runs": 4}, {"stable": {}}, {"stable": {**parity("bambu")["stable"], "case1": "differs"}}):
            self.assertTrue(judge([*GOOD, {**parity("bambu"), **change}], excused), "nothing excuses a difference there")

    def test_the_phone_build_must_match_too_and_be_the_one_in_the_app(self):
        self.assertTrue(judge([*GOOD, {**parity("bambu"), "arm_runs": 4}]))
        for change in ({"arm_default_runs": 9}, {"arm_default": {}}, {"arm_default": {"varying": "differs"}}, {"arm_default": {"varying": "failed"}}):
            with self.subTest(change=change):
                self.assertTrue(judge([*GOOD, {**parity("bambu"), **change}], {**NEED, "known": {"bambu": {"varying": "reason"}}}))
        for engine in gate.ENGINES:
            excused = {**NEED, "known": {engine: {"case1": "reason"}}}
            for change in ({"arm": {}}, {"arm": {**parity(engine)["arm"], "case1": "differs"}}, {"arm_sha256": None}, {"arm_sha256": "2"}):
                with self.subTest(engine, change=change):
                    self.assertTrue(judge([*GOOD, {**parity(engine), **change}], excused))

    def test_reviews_are_for_this_commit_by_two_models_with_nothing_open(self):
        rest = GOOD[:4]
        self.assertTrue(judge([*rest, review("one"), review("one")]))
        self.assertTrue(judge([*rest, review("go/one"), review("zen/one-free")]), "one model from two providers")
        self.assertTrue(judge([*rest, review("one"), review("two", commit=OLD)]))
        self.assertTrue(judge([*GOOD, review("three", passed=False)]))
        self.assertTrue(judge([*GOOD, review("zen/three-free", passed=False), review("three")]), "asked again until it passed")
        self.assertTrue(judge([*GOOD, review("three", False), review("three", False, said="2"), review("three", judged=["2"])]))
        self.assertEqual([], judge([*GOOD, review("three", False), review("three", False, said="2"), review("three", judged=["1", "2"])]))
        self.assertEqual([], judge([*GOOD, review("three", passed=False, commit=OLD), review("three")]))
        self.assertTrue(judge([*GOOD, review("one", passed=False)]), "a later failure outweighs an earlier pass")

    def test_coderabbit_must_have_reviewed_this_commit(self):
        skipped = {**CHECK, "output": {"summary": "Result: Success - Review skipped"}}
        for checks in ((), ({**CHECK, "status": "in_progress"},), (skipped,), (CHECK, {**skipped, "started_at": "2"}),
                       ({**CHECK, "conclusion": "failure"},), ({**CHECK, "app": {"slug": "github-actions"}},), ({**CHECK, "head_sha": OLD},)):
            self.assertTrue(judge(checks=checks))
        self.assertTrue(judge(others=()))
        self.assertTrue(judge(others=({**RABBIT, "body": RABBIT["body"].replace(HEAD, OLD)},)))
        self.assertTrue(judge(others=({**RABBIT, "user": {"login": "someone"}},)))
        self.assertEqual([], judge(others=(), reviews=({"user": {"login": "coderabbitai[bot]"}, "commit_id": HEAD},)))

    def test_only_the_maintainers_records_count(self):
        self.assertTrue(judge(author="someone"))

    def test_a_damaged_record_refuses(self):
        record = comment(phone("orca"), 5)["body"]
        for body in (record + "\n" + record, "", "```json\n{\n```", "```json\n[]\n```", '```json\n{"kind": "review"}\n```'):
            with self.assertRaises(gate.Refused):
                gate.records([{**comment({}, 5), "body": gate.MARKER + "\n" + body}])

    def test_outside_work_drafts_and_removals_need_approval(self):
        label = [{"name": gate.approval_label(["X1"])}]
        for change in ({"user": {"login": "someone"}}, {"head": {"sha": HEAD, "repo": {"full_name": "x/r"}}}, {"head": {"sha": HEAD, "repo": None}}):
            self.assertTrue(judge(pr={**PR, **change, "labels": label}))
            approval = {"user": {"login": gate.MAINTAINER}, "state": "APPROVED", "commit_id": HEAD}
            self.assertEqual([], judge(pr={**PR, **change}, reviews=[approval]))
            for spoiled in ([{**approval, "commit_id": OLD}], [{**approval, "user": {"login": "someone"}}], [approval, {**approval, "state": "CHANGES_REQUESTED"}],
                            [{**approval, "state": "COMMENTED"}]):
                self.assertTrue(judge(pr={**PR, **change}, reviews=spoiled))
        self.assertTrue(judge(pr={**PR, "draft": True}))
        removed = {**NEED, "removed": ["X1"]}
        self.assertTrue(judge(need=removed))
        self.assertEqual([], judge(need=removed, pr={**PR, "labels": label}))
        self.assertTrue(judge(need={**NEED, "removed": ["X1", "P1S"]}, pr={**PR, "labels": label}), "approved for less")


class RequirementsTest(unittest.TestCase):
    """What a change must prove, on a small repository."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)
        subprocess.run(["git", "init", "-q", "."], check=True)
        kind = 'BAMBU("bambu", "Bambu Studio", "1.0", "a"),\n ORCA("orca", "OrcaSlicer", "2.0", "b")'
        self.write({gate.ENGINE_KIND: kind, gate.VERSION_FILE: '    versionCode = 6\n    versionName = "0.1.5"\n    minSdk = 26\n',
                    "engine/a.c": "1", "engine/orca/b.py": "1", "docs/x.txt": "1", "app/A.kt": "1",
                    "equivalence/profiles.json": '{"printers": {"X1": {}, "A1": {}}}', "equivalence/schema.json": '{"wall_loops": {}}'})
        self.base = self.commit()

    def write(self, files):
        for path, text in files.items():
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text)

    def commit(self):
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"], check=True)
        return gate.git("rev-parse", "HEAD").decode().strip()

    def need(self, files):
        self.write(files)
        return gate.requirements(self.base, self.commit())

    def test_a_version_bump_needs_nothing_more(self):
        need = self.need({gate.VERSION_FILE: '    versionCode = 7\n    versionName = "0.1.6"\n    minSdk = 26\n'})
        self.assertEqual((False, [], []), (need["reviews"], need["phone"], need["parity"]))

    def test_a_bump_hiding_another_change_needs_everything(self):
        need = self.need({gate.VERSION_FILE: '    versionCode = 7\n    versionName = "0.1.6"\n    minSdk = 21\n'})
        self.assertEqual((True, ["bambu", "orca"]), (need["reviews"], need["phone"]))

    def test_docs_need_reviews_only(self):
        need = self.need({"docs/x.txt": "2", "tools/gate/new.py": "x"})
        self.assertEqual((True, [], []), (need["reviews"], need["phone"], need["parity"]))

    def test_a_new_catalog_needs_the_phone_to_confirm_it(self):
        self.assertEqual(["bambu", "orca"], self.need({gate.CATALOG: '{"bambu": ["x"], "orca": ["x"]}'})["phone"])

    def test_unknown_files_count_as_app(self):
        self.assertEqual(["bambu", "orca"], self.need({"something.new": "x"})["phone"])

    def test_engine_changes_need_the_comparison(self):
        self.assertEqual(["orca"], self.need({"engine/orca/b.py": "2"})["parity"])
        self.assertEqual(["bambu", "orca"], self.need({"engine/a.c": "2"})["parity"])
        self.assertEqual(["bambu", "orca"], self.need({"third_party/bambustudio/a.cpp": "2"})["parity"], "sources aren't committed; if they ever are")

    def test_changes_to_the_comparison_need_it_run_again(self):
        self.assertEqual(["bambu", "orca"], self.need({"equivalence/pandy_equiv/compare.py": "2"})["parity"])

    def test_only_bambu_is_compared_by_the_equivalence_runner(self):
        self.assertEqual(["bambu"], self.need({"equivalence/run.py": "2"})["parity"])
        self.base = gate.git("rev-parse", "HEAD").decode().strip()
        self.assertEqual([], self.need({"equivalence/tests/test_x.py": "2"})["parity"])

    def test_everything_the_equivalence_runner_uses_is_compared(self):
        repo = Path(__file__).resolve().parents[2]
        files = [p for p in gate.git("-C", str(repo), "ls-files", "equivalence").decode().split() if gate.in_app(p) and not p.startswith("equivalence/tests/")]
        beside = {Path(p).stem for p in files if "bambu" not in gate.compared(p)}
        self.assertEqual({"distribution", "fuzzy_stats", "geometry", "heap_probe", "matrix", "yellow_diagnostics"}, beside, "studies that no record uses")
        used = [p for p in files if p.endswith(".py") and Path(p).stem not in beside] + ["tools/gate/comparing.py", "engine/orca/smoke.py", "engine/orca/phone-smoke.py"]
        for path in used:
            self.assertIsNone(re.search(rf"import .*\b({'|'.join(beside)})\b|\bfrom ({'|'.join(beside)}) ", (repo / path).read_text()), path)
        for c in ("fixed_random", "trace_random"):  # they decide a case with seeds
            self.assertIn(f"equivalence/pandy_equiv/fixed_random/{c}.c", files)

    def test_an_engine_version_change_needs_its_comparison(self):
        self.assertEqual(["orca"], self.need({gate.ENGINE_KIND: Path(gate.ENGINE_KIND).read_text().replace('"2.0"', '"2.1"')})["parity"])

    def test_an_unreadable_version_refuses(self):
        with self.assertRaises(gate.Refused):
            self.need({gate.ENGINE_KIND: "moved"})

    def test_removed_printers_and_settings_are_named(self):
        self.write({gate.CATALOG: '{"bambu": ["printer X1", "printer A1"], "orca": ["printer X1"]}'})
        self.base = self.commit()
        self.assertEqual(["bambu printer X1"], self.need({gate.CATALOG: '{"bambu": ["printer A1", "new"], "orca": ["printer X1"]}'})["removed"])
        Path(gate.CATALOG).unlink()
        self.assertEqual(4, len(self.need({})["removed"]) + 1)

    def test_known_differences_need_reasons(self):
        listed = {"bambu 1.1": {"vase": "Differs like the official build differs from itself"}}
        kind = Path(gate.ENGINE_KIND).read_text().replace('"1.0"', '"1.1"')
        self.assertEqual({"bambu": listed["bambu 1.1"]}, self.need({gate.ENGINE_KIND: kind, gate.KNOWN_DIFFERENCES: json.dumps(listed)})["known"])
        with self.assertRaises(gate.Refused):
            self.need({gate.KNOWN_DIFFERENCES: '{"bambu 1.1": {"vase": "ok"}}'})

    def test_app_code_changes_keep_the_engine_comparison(self):
        self.write({"app/A.kt": "2"})
        head = self.commit()
        self.assertNotEqual(gate.app_digest(self.base), gate.app_digest(head))
        self.assertEqual(gate.engine_digest(self.base, "bambu"), gate.engine_digest(head, "bambu"))
        self.write({"engine/orca/b.py": "2"})
        self.assertEqual(gate.engine_digest(head, "bambu"), gate.engine_digest(self.commit(), "bambu"))

    def test_a_comparison_stays_good_exactly_until_a_change_needs_a_new_one(self):
        for path in ("equivalence/tests/test_x.py", "equivalence/schema.json", "equivalence/run.py", "equivalence/pandy_equiv/a.py", "engine/new.c", "engine/orca/new.py", "app/A.kt"):
            before = {e: gate.engine_digest(self.base, e) for e in gate.ENGINES}
            need = self.need({path: "new"})
            self.base = gate.git("rev-parse", "HEAD").decode().strip()
            with self.subTest(path):
                self.assertEqual(need["parity"], sorted(e for e in gate.ENGINES if gate.engine_digest(self.base, e) != before[e]))


if __name__ == "__main__":
    unittest.main()
