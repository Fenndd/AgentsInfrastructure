"""Offline tests for the usage reader and the one-time setup: synthetic screens, no CLI process, no pip, no network.
Screens below are synthetic, not real readings."""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS = Path(__file__).resolve().parent.parent / ".claude" / "hooks"
sys.dont_write_bytecode = True  # importing the hooks must not leave __pycache__ in .claude/hooks
sys.path.insert(0, str(HOOKS))
import usage_guard as ug  # noqa: E402
import usage_reader as ur  # noqa: E402
import setup_usage_reader as setup  # noqa: E402

TZ = "Europe/Berlin"
NOW = datetime(2026, 12, 3, 18, 30, tzinfo=ZoneInfo(TZ)).timestamp()  # 18:30 local; reset 22:50 is 4h20 ahead


def screen(pct="89", reset="10:50pm", tz=TZ, week=True, session=True):
    s = ["> /usage", ""]
    if session:
        s += ["  Current session", f"  ████████████████████▌   {pct}% used", f"  Resets {reset} ({tz})", ""]
    if week:
        s += ["  Current week (all models)", "  ███▌   35% used", f"  Resets Dec 8, 11am ({tz})"]
    return s


class Parse(unittest.TestCase):
    def test_reads_session_not_week(self):
        pct, reset, tz = ur.parse_screen(screen(), TZ, NOW)
        self.assertEqual((pct, tz), (89.0, TZ))
        self.assertEqual(datetime.fromtimestamp(reset, ZoneInfo(TZ)).strftime("%H:%M"), "22:50")

    def test_zone_can_be_detected_when_not_expected(self):
        self.assertEqual(ur.parse_screen(screen(tz="America/New_York", reset="4:50pm"), None, NOW)[2], "America/New_York")

    def test_fail_closed(self):
        cases = {
            "weekly_only_or_no_session_block": screen(session=False),
            "timezone_mismatch": screen(tz="America/New_York"),
            "malformed_session_block": screen(pct="n/a"),
            "reset_outside_5h_window": screen(reset="11:50pm"),
            "trust_prompt": ["Do you trust the files in this folder?"],
            "no_session_block": ["nothing here"],
            "ambiguous_session_block": screen() + screen(week=False),
        }
        for want, lines in cases.items():
            with self.subTest(want), self.assertRaises(ur.Refused) as cm:
                ur.parse_screen(lines, TZ, NOW)
            self.assertEqual(str(cm.exception), want)

    def test_reset_rolls_to_next_day(self):
        late = datetime(2026, 12, 3, 23, 30, tzinfo=ZoneInfo(TZ)).timestamp()
        _, reset, _ = ur.parse_screen(screen(reset="1am"), TZ, late)
        self.assertEqual(reset - late, 90 * 60)

    def test_utc_and_gmt_zones_are_accepted_unknown_ones_fail_closed(self):
        now = datetime(2026, 12, 3, 18, 30, tzinfo=ZoneInfo("UTC")).timestamp()
        for zone in ("UTC", "GMT"):
            with self.subTest(zone):
                pct, reset, tz = ur.parse_screen(screen(tz=zone, reset="10pm"), None, now)
                self.assertEqual((tz, reset - now), (zone, 3.5 * 3600))
                self.assertEqual(ur.parse_screen(screen(tz=zone, reset="10pm"), zone, now)[2], zone)
        for zone in ("Mars", "Not/AZone", "used"):
            with self.subTest(zone), self.assertRaises(ur.Refused) as cm:
                ur.parse_screen(screen(tz=zone, reset="10pm"), None, now)
            self.assertEqual(str(cm.exception), "unknown_timezone")

    def test_reset_with_month_and_day_rolls_over_the_year(self):
        eve = datetime(2026, 12, 31, 23, 0, tzinfo=ZoneInfo(TZ)).timestamp()
        _, reset, _ = ur.parse_screen(screen(reset="Jan 1, 1am"), TZ, eve)
        self.assertEqual(reset - eve, 2 * 3600)
        same_year = datetime(2026, 12, 3, 20, 0, tzinfo=ZoneInfo(TZ)).timestamp()
        self.assertEqual(ur.parse_screen(screen(reset="Dec 4, 12am"), TZ, same_year)[1] - same_year, 4 * 3600)
        for reset in ("Feb 30, 1am", "Foo 1, 1am"):
            with self.subTest(reset), self.assertRaises(ur.Refused) as cm:
                ur.parse_screen(screen(reset=reset), TZ, eve)
            self.assertEqual(str(cm.exception), "malformed_reset")
        with self.assertRaises(ur.Refused) as cm:
            ur.parse_screen(screen(reset="Jan 1, 9am"), TZ, eve)  # ten hours away
        self.assertEqual(str(cm.exception), "reset_outside_5h_window")


class WaitLoops(unittest.TestCase):
    def test_loops_stop_at_the_deadline_and_never_spin_past_it(self):
        ticks = {"t": 0.0, "calls": 0}

        def clock():
            ticks["t"] += 0.1
            return ticks["t"]

        def settle(quiet, until):
            ticks["calls"] += 1
        ur.settle_until(settle, lambda: False, 0.5, end=100.0, deadline=2.0, clock=clock)
        self.assertLessEqual(ticks["calls"], 20, "ends near the deadline (2.0 s of fake time), not at `end`")
        ticks.update(calls=0)
        ur.settle_until(settle, lambda: False, 0.5, end=100.0, deadline=-1.0, clock=clock)
        self.assertEqual(ticks["calls"], 0, "after the deadline settle is not called at all")
        ur.settle_until(settle, lambda: True, 0.5, end=100.0, deadline=1e9, clock=clock)
        self.assertEqual(ticks["calls"], 0, "already satisfied")


class Rows(unittest.TestCase):
    """Rows as rendered by CLI 2.1.211 / 2.1.336 (shapes observed in echo-only runs; text is generic)."""

    def test_prompt_and_echo(self):
        self.assertTrue(ur.PROMPT.match('>\xa0Try "write a test"'))
        self.assertTrue(ur.ECHO.match(">\xa0/usage"))
        for row in ["  > No, start without it", "  > /usage                Show session cost, plan usage",
                    "  /usage                 Show session cost", ">\xa0/usage-credits", ">\xa0/usage now"]:
            with self.subTest(row):
                self.assertFalse(ur.ECHO.match(row))
                self.assertFalse(ur.PROMPT.match(row) and row.startswith(" "))
        self.assertTrue(ur.MENU.match("  > No, start without it"))
        self.assertFalse(ur.MENU.match('>\xa0Try "x"'))

    def test_clean_env(self):
        os.environ["CLAUDE_CODE_SIMPLE"] = os.environ["ANTHROPIC_BASE_URL"] = "x"
        try:
            env = ur.clean_env()
        finally:
            del os.environ["CLAUDE_CODE_SIMPLE"], os.environ["ANTHROPIC_BASE_URL"]
        self.assertFalse([k for k in env if k.upper().startswith(("CLAUDE", "ANTHROPIC"))])
        self.assertEqual(env["DISABLE_AUTOUPDATER"], "1")


class Collect(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = self.temp.name
        ug.atomic_write_json(os.path.join(self.home, "config.json"), {"probe_cwd": "probe", "expect_tz": TZ})

    def reader(self, pct, resets):
        return lambda cwd, tz, exe, timeout: ({"pct": pct, "resets_at": resets, "tz": tz}, [])

    def test_writes_reading_atomically_and_records_success(self):
        r = ur.collect(self.home, reader=self.reader(91, NOW + 3600), clock=lambda: NOW)
        self.assertEqual(ug.read_json(os.path.join(self.home, "reading.json")), r)
        self.assertEqual((r["pct"], r["source"], r["read_at"], r["window"]), (91, "cli-usage", int(NOW), f"5h-{int(NOW + 3600)}"))
        self.assertEqual(ug.read_reading(self.home)["pct"], 91)
        last = ug.read_json(os.path.join(self.home, "last_attempt.json"))
        self.assertTrue(last["ok"])
        self.assertEqual(last["fails"], 0)
        self.assertEqual([n for n in os.listdir(self.home) if n.endswith(".tmp")], [])

    def test_window_kept_across_rounding_differences_but_new_window_is_new(self):
        a = ur.collect(self.home, reader=self.reader(50, NOW + 3600), clock=lambda: NOW)
        b = ur.collect(self.home, reader=self.reader(60, NOW + 3600 - 60), clock=lambda: NOW + 60)  # 22:50 vs 22:49
        self.assertEqual((a["window"], a["resets_at"]), (b["window"], b["resets_at"]))
        c = ur.collect(self.home, reader=self.reader(5, NOW + 3600 + 5 * 3600), clock=lambda: NOW + 3700)
        self.assertNotEqual(c["window"], a["window"])

    def test_refusal_is_recorded_with_growing_failure_count_and_no_reading(self):
        def refuse(*a):
            raise ur.Refused("trust_prompt")
        for expected in (1, 2):
            with self.assertRaises(ur.Refused):
                ur.collect(self.home, reader=refuse, clock=lambda: NOW)
            last = ug.read_json(os.path.join(self.home, "last_attempt.json"))
            self.assertEqual((last["ok"], last["fails"], last["refused"]), (False, expected, "trust_prompt"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "reading.json")))
        self.assertTrue(ug.failed_recently(self.home, NOW + 100))
        self.assertFalse(ug.failed_recently(self.home, NOW + 1300))

    def test_unconfigured_refuses(self):
        os.remove(os.path.join(self.home, "config.json"))
        with self.assertRaises(ur.Refused) as cm:
            ur.collect(self.home, reader=self.reader(1, NOW + 60), clock=lambda: NOW)
        self.assertEqual(str(cm.exception), "not_configured")

    def test_release_lock_by_token(self):
        token = ug.acquire_lock(self.home, NOW)
        ug.release_lock(self.home, token)
        self.assertFalse(os.path.exists(os.path.join(self.home, "reader.lock")))


class Setup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name, "agent-usage")
        self.lines, self.cmds = [], []

    def args(self, **kw):
        base = dict(home=str(self.home), probe_dir=None, expect_tz=None, exe="claude.exe", skip_pip=False, dry_run=False)
        return SimpleNamespace(**{**base, **kw})

    def runner(self, reader_replies):
        replies = iter(reader_replies)

        def run(cmd, **kw):
            self.cmds.append(cmd)
            if "usage_reader.py" in " ".join(map(str, cmd)):
                return SimpleNamespace(returncode=0, stdout=json.dumps(next(replies)) + "\n", stderr="")
            if "venv" in cmd:  # create the fake venv python the real command would create
                py = Path(ug.venv_python(str(self.home)))
                py.parent.mkdir(parents=True, exist_ok=True)
                py.write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return run

    def test_dependency_wcwidth_is_pinned_and_shown_honestly_in_the_plan(self):
        self.assertTrue(any(p.startswith("wcwidth==") for p in setup.PINS))
        self.assertTrue(all("==" in p for p in setup.PINS))
        setup.setup(self.args(dry_run=True), runner=self.runner([]), out=self.lines.append, windows=True)
        plan = "\n".join(self.lines)
        for pin in setup.PINS:
            self.assertIn(pin, plan)

    def test_reader_is_started_without_bytecode_writing(self):
        run = self.runner([{"ok": True, "tz": TZ, "pct": 7.0, "resets_at": 1}, {"ok": True, "pct": 7.0}])
        setup.setup(self.args(), runner=run, out=self.lines.append, windows=True)
        readers = [c for c in self.cmds if "usage_reader.py" in " ".join(map(str, c))]
        self.assertEqual(len(readers), 2)
        self.assertTrue(all(c[1:3] == ["-B", "-I"] for c in readers), readers)

    def test_dry_run_changes_nothing(self):
        self.assertEqual(setup.setup(self.args(dry_run=True), runner=self.runner([]), out=self.lines.append, windows=True), 0)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.cmds, [])

    def test_non_windows_is_a_noop(self):
        self.assertEqual(setup.setup(self.args(), runner=self.runner([]), out=self.lines.append, windows=False), 0)
        self.assertFalse(self.home.exists())

    def test_success_writes_config_with_detected_zone_and_pinned_install(self):
        run = self.runner([{"ok": True, "tz": TZ, "pct": 7.0, "resets_at": 1}, {"ok": True, "pct": 7.0}])
        self.assertEqual(setup.setup(self.args(), runner=run, out=self.lines.append, windows=True), 0)
        cfg = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["expect_tz"], cfg["exe"]), (TZ, "claude.exe"))
        self.assertEqual(Path(cfg["probe_cwd"]), self.home / "probe")
        pip = next(c for c in self.cmds if "pip" in c)
        self.assertEqual([p for p in pip if "==" in p], setup.PINS)
        self.assertTrue(any("detect-tz" in " ".join(map(str, c)) for c in self.cmds))

    def test_untrusted_probe_prints_manual_step_and_writes_no_config(self):
        run = self.runner([{"ok": False, "refused": "trust_prompt"}])
        self.assertEqual(setup.setup(self.args(), runner=run, out=self.lines.append, windows=True), 2)
        text = "\n".join(self.lines)
        self.assertIn("never edits ~/.claude.json", text)
        self.assertIn(str(self.home / "probe"), text)
        self.assertFalse((self.home / "config.json").exists())

    def test_existing_trusted_folder_and_given_zone_skip_detection(self):
        probe = Path(self.temp.name, "trusted")
        run = self.runner([{"ok": True, "pct": 3.0}])
        self.assertEqual(setup.setup(self.args(probe_dir=str(probe), expect_tz=TZ, skip_pip=True), runner=run,
                                     out=self.lines.append, windows=True), 0)
        self.assertEqual(json.loads((self.home / "config.json").read_text(encoding="utf-8"))["probe_cwd"], str(probe))
        self.assertFalse(any("pip" in c for c in self.cmds))
        self.assertFalse(any("detect-tz" in " ".join(map(str, c)) for c in self.cmds))


class NoBytecode(unittest.TestCase):
    def test_reader_and_setup_leave_no_pycache_next_to_the_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            hooks = Path(tmp, ".claude", "hooks")
            hooks.mkdir(parents=True)
            for name in ("usage_guard.py", "usage_reader.py", "setup_usage_reader.py"):
                shutil.copy(HOOKS / name, hooks / name)
            env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
            for name in ("usage_reader.py", "setup_usage_reader.py"):
                done = subprocess.run([sys.executable, "-I", str(hooks / name), "--help"], capture_output=True, text=True, env=env)
                self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse((hooks / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
