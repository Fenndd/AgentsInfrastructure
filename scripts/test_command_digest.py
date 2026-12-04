"""Tests for the command-digest skill using synthetic child commands only."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

from _skilltools import DIGEST, SOURCE, py, tool

NOISY_OK = "import sys\nfor i in range(300): print('ok test_%d passed' % i)\nsys.exit(0)"
NOISY_FAIL = ("import sys\nfor i in range(300): print('ok test_%d passed' % i)\n"
              "print('FAILED test_7: assertion error'); sys.exit(7)")
UNIQUE_BUILD = ("import sys\nimport hashlib\nfor i in range(200): print('compile ' + hashlib.md5(str(i).encode()).hexdigest())\n"
                "print('error: unresolved symbol foo'); sys.exit(2)")


class DigestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()

    def run_digest(self, *args):
        return tool(SOURCE, DIGEST, self.root, *args)

    def observations(self):
        path = self.root / ".agent-local/command-digest/observations.jsonl"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_quiet_command_untouched_never_a_candidate_and_exit_preserved(self):
        for _ in range(4):
            done = self.run_digest("run", "--", *py("import sys; print('hello'); print('err', file=sys.stderr); sys.exit(3)"))
            self.assertEqual(done.returncode, 3)
            self.assertIn("hello", done.stdout)
            self.assertIn("err", done.stdout)
            self.assertNotIn("[digest]", done.stdout)
        self.assertEqual(len(self.observations()), 4)
        self.assertFalse(list((self.root / ".agent-local/command-digest").glob("logs/*")))
        self.assertEqual(json.loads(self.run_digest("list").stdout)["candidates"], {})
        refused = self.run_digest("scaffold", "--name", "quiet", "--", *py("print(1)"))
        self.assertEqual(refused.returncode, 3)
        self.assertFalse((self.root / ".agents/command-wrappers.json").exists())

    def test_noisy_failure_keeps_exit_status_signal_and_full_log(self):
        done = self.run_digest("run", "--", *py(NOISY_FAIL))
        self.assertEqual(done.returncode, 7)
        self.assertIn("FAILED test_7", done.stdout)
        self.assertLess(len(done.stdout), 5000)
        log = next(self.root.glob(".agent-local/command-digest/logs/*.log"))
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 301)
        self.assertEqual(lines[150], "ok test_150 passed")
        self.assertIn(log.name, done.stdout)
        raw = self.run_digest("run", "--raw", "--", *py(NOISY_FAIL))
        self.assertEqual(raw.returncode, 7)
        self.assertEqual(len(raw.stdout.splitlines()), 301)

    def test_wrapper_grows_on_second_noisy_run_then_is_reused(self):
        first = self.run_digest("run", "--", *py(NOISY_OK))
        self.assertNotIn("candidate", first.stdout)
        self.assertEqual(self.run_digest("scaffold", "--name", "early", "--", *py(NOISY_OK)).returncode, 3)
        second = self.run_digest("run", "--", *py(NOISY_OK))
        self.assertIn("candidate", second.stdout)
        self.assertEqual(self.run_digest("scaffold", "--name", "demo-check", "--", *py(NOISY_OK)).returncode, 0)
        self.assertEqual(self.run_digest("wrap", "demo-check").returncode, 2)  # unverified wrappers are not used
        verified = self.run_digest("verify", "demo-check")
        self.assertEqual(verified.returncode, 0, verified.stderr)
        again = self.run_digest("run", "--", *py(NOISY_OK))
        self.assertIn("wrapper=demo-check", again.stdout)
        registry = json.loads((self.root / ".agents/command-wrappers.json").read_text(encoding="utf-8"))
        self.assertTrue(registry["wrappers"]["demo-check"]["verified"])
        self.assertNotIn("test_150", json.dumps(registry))  # no output in the tracked file

    def test_failing_command_wrapper_preserves_status_and_log(self):
        for _ in range(2):
            self.run_digest("run", "--", *py(NOISY_FAIL))
        self.assertEqual(self.run_digest("scaffold", "--name", "implicit", "--", *py(NOISY_FAIL)).returncode, 3)  # nonzero must be declared
        self.assertEqual(self.run_digest("scaffold", "--name", "failing", "--expect-exit", "7", "--", *py(NOISY_FAIL)).returncode, 0)
        self.assertEqual(self.run_digest("verify", "failing").returncode, 0)
        done = self.run_digest("wrap", "failing")
        self.assertEqual(done.returncode, 7)
        self.assertIn("FAILED test_7", done.stdout)

    def test_observations_hold_no_arguments_or_output(self):
        marker = "needle-argument-xyz"
        self.run_digest("run", "--", *py("import sys; print('needle-output-abc ' * 400); print(sys.argv[1])" ), marker)
        self.run_digest("run", "--", *py("print('x')"))
        text = (self.root / ".agent-local/command-digest/observations.jsonl").read_text(encoding="utf-8")
        for secret in (marker, "needle-output-abc", "print("):
            self.assertNotIn(secret, text)
        self.assertEqual(self.run_digest("scaffold", "--name", "s", "--", *py("print(1)"), "--token=abcdef").returncode, 2)

    def test_secret_like_output_is_redacted_in_summary_not_log(self):
        code = "for i in range(120): print('line', i)\nprint('password=hunter2hunter2 failed')"
        done = self.run_digest("run", "--", *py(code))
        self.assertNotIn("hunter2", done.stdout)
        self.assertIn("hunter2", next(self.root.glob(".agent-local/command-digest/logs/*.log")).read_text(encoding="utf-8"))

    def test_two_projects_grow_different_wrappers_from_their_own_output(self):
        other = Path(self.temp.name) / "other"
        other.mkdir()
        for _ in range(2):
            self.run_digest("run", "--", *py(NOISY_OK))
            tool(SOURCE, DIGEST, other, "run", "--", *py(UNIQUE_BUILD))
        self.assertEqual(self.run_digest("scaffold", "--name", "tests", "--", *py(NOISY_OK)).returncode, 0)
        self.assertEqual(tool(SOURCE, DIGEST, other, "scaffold", "--name", "build", "--expect-exit", "2", "--", *py(UNIQUE_BUILD)).returncode, 0)
        a = json.loads((self.root / ".agents/command-wrappers.json").read_text(encoding="utf-8"))["wrappers"]["tests"]
        b = json.loads((other / ".agents/command-wrappers.json").read_text(encoding="utf-8"))["wrappers"]["build"]
        self.assertEqual((a["profile"], b["profile"]), ("dedupe", "signal"))
        self.assertNotEqual(a["argv"], b["argv"])


    def registry(self):
        path = self.root / ".agents/command-wrappers.json"
        return json.loads(path.read_text(encoding="utf-8"))["wrappers"] if path.exists() else {}

    def test_no_positional_argument_is_persisted_outside_the_wrapper_registry(self):
        private = ("customer-acme", "internal-codename", "report.py")
        self.run_digest("run", "--", sys.executable, private[0])  # subcommand-shaped private positional
        self.run_digest("run", "--", sys.executable, "-m", private[1])
        self.run_digest("run", "--", sys.executable, private[2], "more-private")
        for _ in range(2):
            self.run_digest("run", "--", *py(NOISY_OK), "second-private")
        local = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (self.root / ".agent-local/command-digest").glob("*")
                        if p.is_file())
        listing = self.run_digest("list").stdout
        for text in (*private, "more-private", "second-private", "print(", str(self.root), self.temp.name):
            self.assertNotIn(text, local)
            self.assertNotIn(text, listing)
        self.assertTrue(all(" " not in row["sig"] for row in self.observations()))

    def test_legacy_observation_labels_are_scrubbed_on_prune(self):
        path = self.root / ".agent-local/command-digest/observations.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"sig": "python customer-acme", "ah": "x", "noisy": False}) + "\n", encoding="utf-8")
        self.run_digest("prune")
        self.assertNotIn("customer-acme", path.read_text(encoding="utf-8"))

    def test_command_variants_do_not_borrow_evidence(self):
        noisy_a = NOISY_OK + "\n# variant a"
        quiet_b = "print('quiet variant')"
        for _ in range(2):
            self.run_digest("run", "--", *py(noisy_a))
            self.run_digest("run", "--", *py(quiet_b))
        # same executable and shape, different exact argv: no evidence of its own
        refused = self.run_digest("scaffold", "--name", "borrowed", "--", *py(quiet_b))
        self.assertEqual(refused.returncode, 3)
        self.assertEqual(self.run_digest("scaffold", "--name", "other-variant", "--", *py(NOISY_OK + "\n# variant c")).returncode, 3)
        self.assertEqual(len(json.loads(self.run_digest("list").stdout)["candidates"]), 1)
        self.assertEqual(self.run_digest("scaffold", "--name", "variant-a", "--", *py(noisy_a)).returncode, 0)

    def test_same_arguments_in_another_directory_are_a_different_command(self):
        sub = self.root / "sub"
        sub.mkdir()
        for _ in range(2):
            self.run_digest("run", "--", *py(NOISY_OK))
        self.assertEqual(tool(SOURCE, DIGEST, self.root, "scaffold", "--name", "elsewhere", "--", *py(NOISY_OK), cwd=sub).returncode, 3)
        for _ in range(2):
            tool(SOURCE, DIGEST, self.root, "run", "--", *py(NOISY_OK), cwd=sub)
        self.assertEqual(tool(SOURCE, DIGEST, self.root, "scaffold", "--name", "in-sub", "--", *py(NOISY_OK), cwd=sub).returncode, 0)
        self.assertEqual(self.registry()["in-sub"]["cwd"], "sub")
        self.assertEqual(tool(SOURCE, DIGEST, self.root, "verify", "in-sub").returncode, 0)
        self.assertNotIn("wrapper=in-sub", self.run_digest("run", "--", *py(NOISY_OK)).stdout)  # root run is not the sub wrapper
        self.assertIn("wrapper=in-sub", tool(SOURCE, DIGEST, self.root, "run", "--", *py(NOISY_OK), cwd=sub).stdout)

    def test_second_candidate_is_not_suppressed_by_an_existing_wrapper_of_the_same_family(self):
        other = NOISY_OK + "\n# second command"
        for code in (NOISY_OK, other, NOISY_OK, other):
            self.run_digest("run", "--", *py(code))
        self.assertEqual(self.run_digest("scaffold", "--name", "first", "--", *py(NOISY_OK)).returncode, 0)
        self.assertEqual(len(json.loads(self.run_digest("list").stdout)["candidates"]), 1)
        self.assertEqual(self.run_digest("scaffold", "--name", "second", "--", *py(other)).returncode, 0)
        self.assertEqual(self.run_digest("verify", "first").returncode, 0)
        self.assertEqual(self.run_digest("verify", "second").returncode, 0)

    def test_registered_command_is_not_offered_again_and_raw_fallback_remains(self):
        for _ in range(2):
            self.run_digest("run", "--", *py(NOISY_OK))
        self.run_digest("scaffold", "--name", "known", "--", *py(NOISY_OK))
        self.run_digest("verify", "known")
        self.assertEqual(json.loads(self.run_digest("list").stdout)["candidates"], {})
        self.assertEqual(len(self.run_digest("run", "--raw", "--", *py(NOISY_OK)).stdout.splitlines()), 300)

    def test_verify_rejects_changed_exit_or_a_run_that_is_no_longer_noisy(self):
        flag = self.root / "mode.txt"
        code = ("import os, sys\nmode = open('mode.txt').read() if os.path.exists('mode.txt') else ''\n"
                "if mode == 'quiet': print('short')\nelse:\n    [print('ok line %d' % i) for i in range(300)]\n"
                "sys.exit(3 if mode == 'fail' else 0)")
        for _ in range(2):
            self.run_digest("run", "--", *py(code))
        for name in ("changed-exit", "gone-quiet"):
            self.assertEqual(self.run_digest("scaffold", "--name", name, "--", *py(code)).returncode, 0)
        flag.write_text("fail", encoding="utf-8")
        self.assertEqual(self.run_digest("verify", "changed-exit").returncode, 4)
        flag.write_text("quiet", encoding="utf-8")
        self.assertEqual(self.run_digest("verify", "gone-quiet").returncode, 4)
        self.assertFalse(any(e.get("verified") for e in self.registry().values()))
        flag.write_text("", encoding="utf-8")
        self.assertEqual(self.run_digest("verify", "gone-quiet").returncode, 0)

    def test_declared_nonzero_exit_verifies_only_with_that_exit(self):
        for _ in range(2):
            self.run_digest("run", "--", *py(NOISY_FAIL))
        self.assertEqual(self.run_digest("scaffold", "--name", "wrong", "--expect-exit", "9", "--", *py(NOISY_FAIL)).returncode, 3)
        self.assertEqual(self.run_digest("scaffold", "--name", "right", "--expect-exit", "7", "--", *py(NOISY_FAIL)).returncode, 0)
        self.assertEqual(self.registry()["right"]["expect_exit"], 7)
        self.assertEqual(self.run_digest("verify", "right").returncode, 0)
        data = self.registry()
        self.assertTrue(data["right"]["verified"])

    def test_unverified_or_legacy_entries_still_work(self):
        path = self.root / ".agents/command-wrappers.json"
        path.parent.mkdir(parents=True)
        argv = py(NOISY_OK)
        path.write_text(json.dumps({"wrappers": {"legacy": {"argv": argv, "sig": "python -c", "profile": "tail", "tail": 20,
                                                            "max_signal": 15, "verified": True}}}), encoding="utf-8")
        self.assertIn("wrapper=legacy", self.run_digest("run", "--", *argv).stdout)


if __name__ == "__main__":
    unittest.main()
