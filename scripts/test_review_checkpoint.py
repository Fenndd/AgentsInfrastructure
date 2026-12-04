"""Tests for the review-checkpoint skill: resume, stale invalidation, compact reports."""
from pathlib import Path
import json
import tempfile
import unittest

from _skilltools import CHECKPOINT, SOURCE, tool


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ("a1", "a2", "b1"):
            (self.root / "src").mkdir(exist_ok=True)
            (self.root / "src" / f"{name}.txt").write_text(name, encoding="utf-8")
        (self.root / "spec.md").write_text("spec v1", encoding="utf-8")
        self.cp("init", "r1", "--reviewer", "sec", "--reviewer", "qa", "--unit", "A=src/a1.txt,src/a2.txt",
                "--unit", "B=src/b1.txt", "--evidence", "spec.md")

    def cp(self, *args, stdin=None):
        return tool(SOURCE, CHECKPOINT, self.root, *args, stdin=stdin)

    def identity(self, unit):
        return self.cp("identity", "r1", unit).stdout.strip()

    def submit(self, reviewer, unit, result, identity=None):
        return self.cp("submit", "r1", "--reviewer", reviewer, "--unit", unit, "--identity", identity or self.identity(unit),
                       stdin=json.dumps(result))

    def status(self):
        return json.loads(self.cp("status", "r1").stdout)

    def report(self):
        return json.loads(self.cp("report", "r1").stdout)

    def finish_all(self, findings_for=None):
        for reviewer in ("sec", "qa"):
            for unit in ("A", "B"):
                found = [findings_for] if findings_for and (reviewer, unit) == ("sec", "A") else []
                done = self.submit(reviewer, unit, {"status": "complete", "coverage": {"reviewed": "all"}, "findings": found})
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_partial_resume_only_missing_and_complete_clean_is_distinct(self):
        self.assertEqual(len(self.status()["todo"]), 4)
        self.submit("sec", "B", {"status": "complete", "coverage": {"reviewed": "all"}})
        self.submit("sec", "A", {"status": "partial", "coverage": {"reviewed": ["src/a1.txt"]}})
        todo = {(t["reviewer"], t["unit"]): t for t in self.status()["todo"]}
        self.assertNotIn(("sec", "B"), todo)
        self.assertEqual(todo[("sec", "A")]["action"], "resume")
        self.assertEqual(todo[("sec", "A")]["remaining"], ["src/a2.txt"])
        self.assertEqual(todo[("qa", "A")]["action"], "review")
        self.assertEqual(self.report()["verdict"], "incomplete")
        done = self.submit("sec", "A", {"status": "complete", "coverage": {"reviewed": ["src/a2.txt"]}})
        self.assertEqual(done.returncode, 0, done.stderr)
        pair = next(p for p in self.status()["pairs"] if (p["reviewer"], p["unit"]) == ("sec", "A"))
        self.assertEqual(pair["state"], "complete")

    def test_false_complete_claim_is_rejected(self):
        done = self.submit("sec", "A", {"status": "complete", "coverage": {"reviewed": ["src/a1.txt"]}})
        self.assertEqual(done.returncode, 3)
        self.assertIn("src/a2.txt", done.stderr)
        self.assertEqual(self.status()["todo"][0]["action"], "review")

    def test_edit_or_evidence_change_makes_only_affected_results_stale(self):
        self.finish_all()
        self.assertEqual(self.report()["verdict"], "no-findings")
        (self.root / "src/b1.txt").write_text("changed", encoding="utf-8")
        todo = self.status()["todo"]
        self.assertEqual({(t["unit"], t["action"]) for t in todo}, {("B", "redo")})
        self.assertEqual(self.report()["verdict"], "incomplete")
        (self.root / "spec.md").write_text("spec v2", encoding="utf-8")
        self.assertEqual(len(self.status()["todo"]), 4)

    def test_submit_with_identity_from_before_an_edit_is_rejected(self):
        old = self.identity("A")
        (self.root / "src/a1.txt").write_text("edited", encoding="utf-8")
        done = self.submit("sec", "A", {"status": "complete", "coverage": {"reviewed": "all"}}, identity=old)
        self.assertEqual(done.returncode, 4)

    def test_interrupted_write_and_corrupt_result_are_not_trusted(self):
        results = self.root / ".agent-local/reviews/r1/results"
        results.mkdir(parents=True, exist_ok=True)
        (results / "sec__A.json.partial.tmp").write_text('{"status":"complete"', encoding="utf-8")
        (results / "qa__A.json").write_text('{"status": "complete", "iden', encoding="utf-8")
        todo = {(t["reviewer"], t["unit"]): t["action"] for t in self.status()["todo"]}
        self.assertEqual(todo[("sec", "A")], "review")
        self.assertEqual(todo[("qa", "A")], "redo")
        self.assertEqual(self.submit("qa", "A", {"status": "complete", "coverage": {"reviewed": "all"}}).returncode, 0)
        self.assertFalse(list(results.glob("qa__A*.tmp")))

    def test_compact_report_findings_verification_and_escalation(self):
        finding = {"file": "src/a1.txt", "line": 1, "reason": "x" * 1000, "severity": "high"}
        self.finish_all(findings_for=finding)
        report = self.report()
        self.assertEqual(report["verdict"], "findings")
        item = report["findings"][0]
        self.assertEqual(item["evidence"], "src/a1.txt:1")
        self.assertLessEqual(len(item["reason"]), 300)
        self.assertEqual(report["needs_independent_verification"], [item["id"]])
        self.assertEqual(self.cp("verify", "r1", "--finding", item["id"], "--verdict", "confirmed", "--by", "sec").returncode, 3)
        self.assertEqual(self.cp("verify", "r1", "--finding", item["id"], "--verdict", "confirmed", "--by", "judge").returncode, 0)
        after = self.report()
        self.assertEqual(after["findings"][0]["verdict"], "confirmed")
        self.assertEqual(after["needs_independent_verification"], [])
        self.assertLess(len(self.cp("report", "r1").stdout), 3000)
        # editing the unit invalidates both the result and the verdict
        (self.root / "src/a1.txt").write_text("fixed", encoding="utf-8")
        self.assertEqual(self.report()["verdict"], "incomplete")

    def test_rejected_finding_is_dropped_and_scope_change_needs_reset(self):
        finding = {"file": "src/a1.txt", "line": 2, "reason": "r"}
        self.finish_all(findings_for=finding)
        fid = self.report()["findings"][0]["id"]
        self.cp("verify", "r1", "--finding", fid, "--verdict", "rejected", "--by", "judge")
        report = self.report()
        self.assertEqual((report["verdict"], report["rejected"]), ("no-findings", 1))
        changed = self.cp("init", "r1", "--reviewer", "sec", "--unit", "A=src/a1.txt")
        self.assertEqual(changed.returncode, 3)
        self.assertEqual(self.cp("init", "r1", "--reviewer", "sec", "--unit", "A=src/a1.txt", "--reset").returncode, 0)
        self.assertEqual(len(self.status()["todo"]), 1)

    def test_paths_outside_root_rejected(self):
        done = self.cp("init", "r2", "--reviewer", "x", "--unit", "U=../outside")
        self.assertNotEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
