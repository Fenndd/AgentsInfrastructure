"""Install the README payload into disposable projects and exercise the installed tools."""
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest

import validate_infrastructure as checker
from _skilltools import CHECKPOINT, DIGEST, SOURCE, install_payload, py, tool

NOISY = "for i in range(150): print('step', i, 'done')\nprint('warning: slow')"
OTHER = ("import hashlib\nfor i in range(150): print('obj', hashlib.md5(bytes([i])).hexdigest())\n"
         "print('error: link failed'); raise SystemExit(5)")


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.projects = []
        for name in ("alpha", "beta"):
            dest = Path(self.temp.name) / name
            (dest / ".git").mkdir(parents=True)
            self.installed = install_payload(dest)
            self.projects.append(dest)

    def test_install_copies_tools_and_references_resolve(self):
        for dest in self.projects:
            for rel in (DIGEST, CHECKPOINT, "docs/engineering/SUBAGENT_DUTIES.md", "AGENTS.md", ".claude/skills/command-digest/SKILL.md"):
                self.assertTrue((dest / rel).is_file(), rel)
            self.assertEqual(checker.check_links(dest), [])
            self.assertEqual(checker.check_skills(dest), [])
            self.assertEqual(checker.check_skill_scripts(dest), [])
            text = (dest / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("command-digest", text)
            self.assertIn("review-checkpoint", text)
            self.assertFalse((dest / ".agents/command-wrappers.json").exists())  # zero project commands declared
            self.assertFalse((dest / ".agent-local").exists())

    def test_installed_gitignore_covers_local_artifacts(self):
        if not shutil.which("git"):
            self.skipTest("git unavailable")
        dest = self.projects[0]
        subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
        tool(dest, DIGEST, dest, "run", "--", *py(NOISY))
        ignored = subprocess.run(["git", "check-ignore", "-q", ".agent-local/command-digest/observations.jsonl"], cwd=dest)
        self.assertEqual(ignored.returncode, 0)
        status = subprocess.run(["git", "status", "--porcelain", "--", ".agent-local"], cwd=dest, capture_output=True, text=True)
        self.assertEqual(status.stdout, "")

    def test_two_installations_grow_independent_wrappers_with_default_root(self):
        alpha, beta = self.projects
        for _ in range(2):
            for dest, code in ((alpha, NOISY), (beta, OTHER)):
                subprocess.run([__import__("sys").executable, "-B", str(dest / DIGEST), "run", "--", *py(code)],
                               cwd=dest, capture_output=True, text=True)  # no --root: found from cwd
        for dest, name, code, expect in ((alpha, "steps", NOISY, ()), (beta, "objects", OTHER, ("--expect-exit", "5"))):
            self.assertEqual(tool(dest, DIGEST, dest, "scaffold", "--name", name, *expect, "--", *py(code)).returncode, 0)
            self.assertEqual(tool(dest, DIGEST, dest, "verify", name).returncode, 0)
        a = json.loads((alpha / ".agents/command-wrappers.json").read_text(encoding="utf-8"))["wrappers"]
        b = json.loads((beta / ".agents/command-wrappers.json").read_text(encoding="utf-8"))["wrappers"]
        self.assertEqual(list(a), ["steps"])
        self.assertEqual(list(b), ["objects"])
        self.assertNotEqual(a["steps"]["profile"], b["objects"]["profile"])
        failed = tool(beta, DIGEST, beta, "wrap", "objects")
        self.assertEqual(failed.returncode, 5)
        self.assertIn("error: link failed", failed.stdout)
        log = Path(next(l for l in failed.stdout.splitlines() if l.startswith("log: "))[5:])
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 151)
        self.assertEqual(tool(alpha, DIGEST, alpha, "wrap", "objects").returncode, 2)  # wrappers are project-local

    def test_installed_checkpoint_survives_interruption(self):
        dest = self.projects[0]
        (dest / "m.txt").write_text("one", encoding="utf-8")
        run = lambda *a, stdin=None: tool(dest, CHECKPOINT, dest, *a, stdin=stdin)
        run("init", "rv", "--reviewer", "qa", "--unit", "M=m.txt")
        ident = run("identity", "rv", "M").stdout.strip()
        self.assertEqual(run("submit", "rv", "--reviewer", "qa", "--unit", "M", "--identity", ident,
                             stdin=json.dumps({"status": "partial", "coverage": {"reviewed": []}})).returncode, 0)
        self.assertEqual(json.loads(run("status", "rv").stdout)["todo"][0]["action"], "resume")
        (dest / "m.txt").write_text("two", encoding="utf-8")
        self.assertEqual(json.loads(run("status", "rv").stdout)["todo"][0]["action"], "redo")


class SourceTests(unittest.TestCase):
    def test_source_validator_passes(self):
        self.assertEqual(checker.validate(SOURCE), [])


if __name__ == "__main__":
    unittest.main()
