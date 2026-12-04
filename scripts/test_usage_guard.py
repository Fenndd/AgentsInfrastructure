"""Offline tests for the usage guard hook: synthetic readings, sessions and checkpoints; no CLI process, no network."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HOOKS = Path(__file__).resolve().parent.parent / ".claude" / "hooks"
sys.dont_write_bytecode = True  # importing the hook must not leave __pycache__ in .claude/hooks
sys.path.insert(0, str(HOOKS))
import usage_guard as ug  # noqa: E402

NOW = time.time() - 100  # checkpoints written during a test get a real mtime after the notice time
RESET = NOW + 3 * 3600


class GuardCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = os.path.join(self.temp.name, "project")
        self.home = os.path.join(self.temp.name, "agent-usage")
        os.makedirs(self.root)
        os.makedirs(self.home)
        self.spawned = []

    def reading(self, pct, read_at=NOW - 5, resets_at=RESET, window=None, home=None, **extra):
        data = {"pct": pct, "resets_at": resets_at, "read_at": read_at, "source": "cli-usage", **extra}
        if window is not False:
            data["window"] = window or f"5h-{int(resets_at)}"
        ug.atomic_write_json(os.path.join(home or self.home, "reading.json"), data)

    def ready_reader(self):
        """A venv python and a config make the reader 'runnable'; the spawn itself is recorded, not executed."""
        py = Path(ug.venv_python(self.home))
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("", encoding="utf-8")
        Path(self.home, "config.json").write_text("{}", encoding="utf-8")

    def call(self, event="PostToolUse", sid="S1", aid=None, atype=None, now=NOW, tool="Bash", windows=True, **extra):
        data = {"hook_event_name": event, "session_id": sid, "tool_name": tool, **extra}
        if aid:
            data.update(agent_id=aid, agent_type=atype or "general-purpose")
        return ug.handle(data, self.root, self.home, now=now, spawn=lambda *a: self.spawned.append(a), windows=windows,
                         hooks_dir=str(HOOKS))

    def text(self, out):
        self.assertIsNotNone(out)
        return out["hookSpecificOutput"]["additionalContext"]

    def checkpoint(self, sid, name, body, age=0):
        path = Path(self.root, ".agent-local", "checkpoints", sid, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        t = time.time() - age
        os.utime(path, (t, t))
        return path


class ReadingTests(GuardCase):
    def test_adaptive_interval_and_staleness(self):
        r = lambda pct, age, resets=RESET: {"pct": pct, "read_at": NOW - age, "resets_at": resets, "window": "w"}
        cases = [(50, 599, False), (50, 601, True), (69.9, 700, True), (70, 239, False), (70, 241, True), (84, 241, True),
                 (85, 89, False), (85, 91, True), (97, 91, True), (97, 30, False)]
        for pct, age, stale in cases:
            with self.subTest(pct=pct, age=age):
                self.assertEqual(ug.needs_read(r(pct, age), NOW), stale)
        self.assertTrue(ug.needs_read(None, NOW))
        self.assertTrue(ug.needs_read(r(50, 1, resets=NOW - 1), NOW), "an elapsed window needs a new reading")
        self.assertTrue(ug.needs_read(r(50, -300), NOW), "a reading from the future is not trusted")

    def test_reading_validation_and_statusline_style_without_window(self):
        for bad in ({"pct": "90", "resets_at": RESET, "read_at": NOW}, {"pct": 101, "resets_at": RESET, "read_at": NOW},
                    {"pct": True, "resets_at": RESET, "read_at": NOW}, {"pct": 5}):
            ug.atomic_write_json(os.path.join(self.home, "reading.json"), bad)
            self.assertIsNone(ug.read_reading(self.home), bad)
        self.reading(91, window=False, source="statusline")
        got = ug.read_reading(self.home)
        self.assertEqual(got["window"], f"5h-{int(RESET)}")
        self.assertIn("91%", self.text(self.call()))


class SpawnTests(GuardCase):
    def test_stale_reading_spawns_once_single_flight(self):
        self.ready_reader()
        self.reading(40, read_at=NOW - 700)
        self.assertIsNone(self.call())
        self.assertIsNone(self.call(sid="S2", now=NOW + 1))  # another session while the lock is held
        self.assertEqual(len(self.spawned), 1)
        self.assertTrue(os.path.exists(os.path.join(self.home, "reader.lock")))
        token = self.spawned[0][2]
        ug.release_lock(self.home, "other-token")
        self.assertTrue(os.path.exists(os.path.join(self.home, "reader.lock")), "only the owner releases")
        ug.release_lock(self.home, token)
        self.call(now=NOW + 2)
        self.assertEqual(len(self.spawned), 2)

    def test_fresh_reading_or_missing_reading_rules(self):
        self.ready_reader()
        self.reading(40, read_at=NOW - 100)
        self.call()
        self.assertEqual(self.spawned, [], "a fresh reading needs no reader")
        os.remove(os.path.join(self.home, "reading.json"))
        self.call()
        self.assertEqual(len(self.spawned), 1, "a missing reading starts the reader")

    def test_interval_follows_percentage(self):
        self.ready_reader()
        self.reading(88, read_at=NOW - 100)
        self.call()
        self.assertEqual(len(self.spawned), 1)

    def test_lock_stale_and_corrupt(self):
        self.assertIsNotNone(ug.acquire_lock(self.home, NOW))
        self.assertIsNone(ug.acquire_lock(self.home, NOW + 60))
        self.assertIsNotNone(ug.acquire_lock(self.home, NOW + ug.LOCK_STALE + 1), "a stale lock is replaced")
        lock = os.path.join(self.home, "reader.lock")
        Path(lock).write_text("not json", encoding="utf-8")
        old = time.time() - 1000
        os.utime(lock, (old, old))
        self.assertIsNotNone(ug.acquire_lock(self.home, time.time()), "a corrupt old lock counts as stale")

    def test_failure_backoff_and_spawn_error_releases_lock(self):
        self.ready_reader()
        ug.atomic_write_json(os.path.join(self.home, "last_attempt.json"), {"at": NOW - 100, "ok": False, "fails": 1})
        self.call()
        self.assertEqual(self.spawned, [])
        self.call(now=NOW + 600)
        self.assertEqual(len(self.spawned), 1)
        ug.release_lock(self.home, self.spawned[0][2])

        def boom(*a):
            raise OSError("no")
        data = {"hook_event_name": "PostToolUse", "session_id": "S1", "tool_name": "Bash"}
        ug.handle(data, self.root, self.home, now=NOW + 5000, spawn=boom, windows=True, hooks_dir=str(HOOKS))
        self.assertFalse(os.path.exists(os.path.join(self.home, "reader.lock")))


class EarlyDeathAndLockTests(GuardCase):
    def test_reader_that_dies_before_writing_a_result_engages_the_backoff(self):
        self.ready_reader()
        self.reading(40, read_at=NOW - 700)
        self.call()
        self.assertEqual(len(self.spawned), 1)  # the reader then dies before main(): no last_attempt.json, lock left behind
        self.assertFalse(os.path.exists(os.path.join(self.home, "last_attempt.json")))
        self.assertFalse(ug.failed_recently(self.home, NOW + 60), "still within the time a reader may need")
        for offset in (60, 130, 599):
            self.call(now=NOW + offset)
            self.assertEqual(len(self.spawned), 1, offset)
        self.call(now=NOW + 601)
        self.assertEqual(len(self.spawned), 2, "retried after 10 minutes (stale lock taken over)")
        for offset in (601 + 130, 601 + 1199, 1800):
            self.call(now=NOW + offset)
            self.assertEqual(len(self.spawned), 2, offset)
        self.call(now=NOW + 1802)
        self.assertEqual(len(self.spawned), 3, "second consecutive failure: 20 minutes")
        self.assertEqual(ug.read_json(os.path.join(self.home, "last_spawn.json"))["unresolved"], 3)

    def test_a_result_from_the_reader_resolves_the_spawn(self):
        self.ready_reader()
        self.reading(40, read_at=NOW - 700)
        self.call()
        ug.atomic_write_json(os.path.join(self.home, "last_attempt.json"), {"at": NOW + 5, "ok": True, "fails": 0})
        self.assertFalse(ug.failed_recently(self.home, NOW + 300))
        ug.release_lock(self.home, self.spawned[0][2])
        self.call(now=NOW + 700)
        self.assertEqual(len(self.spawned), 2)
        self.assertEqual(ug.read_json(os.path.join(self.home, "last_spawn.json"))["unresolved"], 1)

    def test_break_stale_never_deletes_a_fresh_lock_it_did_not_read(self):
        path = os.path.join(self.home, "x.lock")
        now = time.time()
        for ts, expect_free in ((now, False), (now - 100, True)):
            ug.atomic_write_json(path, {"pid": 1, "ts": ts, "token": "t"})
            self.assertEqual(ug.break_stale(path, now, 10), expect_free, ts)
            self.assertEqual(os.path.exists(path), not expect_free)
        self.assertEqual([n for n in os.listdir(self.home) if n.endswith(".stale")], [])
        self.assertTrue(ug.break_stale(os.path.join(self.home, "missing.lock"), now, 10))

    def test_held_state_lock_skips_silently_and_stale_one_is_taken_over(self):
        self.reading(96)
        spath = os.path.join(self.root, ".agent-local", "usage", "active", "S1__ag1.json")
        lock = spath + ".lock"
        token = ug.take_lock(lock, time.time(), ug.STATE_LOCK_STALE)
        self.assertIsNotNone(token)
        started = time.monotonic()
        self.assertIsNone(self.call(aid="ag1"), "no notice is better than a duplicate")
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(os.path.exists(spath), "state untouched while another process holds the lock")
        ug.drop_lock(lock, token)
        ug.atomic_write_json(lock, {"pid": 1, "ts": time.time() - 60, "token": "dead"})
        self.assertIn("ag1.md", self.text(self.call(aid="ag1")))
        self.assertFalse(os.path.exists(lock), "the lock is released afterwards")

    def test_spawn_command_disables_bytecode_writing(self):
        from unittest import mock
        with mock.patch("subprocess.Popen") as popen:
            ug.spawn_reader(self.home, str(HOOKS), "tok")
        self.assertEqual(popen.call_args[0][0][1:3], ["-B", "-I"])


class NoticeTests(GuardCase):
    def test_below_and_at_threshold_main_text(self):
        self.reading(89)
        self.assertIsNone(self.call())
        self.reading(90)
        text = self.text(self.call(now=NOW + 1))
        for want in ("orchestrator.md", "NOW", "accepted units with commit hashes", "launch only planned units", "record each new subagent",
                     "agent id when known", "do not re-verify",
                     "usage-checkpoints", "Standing project rule"):
            self.assertIn(want, text)
        self.assertNotIn("final result", text)
        self.assertNotIn("fan-out", text)

    def test_subagent_text_differs_and_names_its_file(self):
        self.reading(95)
        text = self.text(self.call(aid="agent123", atype="sonnet-high-lean"))
        self.assertIn("agent123.md", text)
        self.assertNotIn("orchestrator.md", text)
        self.assertIn("Write your checkpoint", text)
        self.assertIn("final result", text)
        for field in ("Unit", "Status", "Done", "Checks", "Next step"):
            self.assertIn(field, text)

    def test_two_concurrent_sessions_each_notified_independently(self):
        self.reading(92)
        a, b = self.text(self.call(sid="A")), self.text(self.call(sid="B"))
        self.assertIn(os.path.join("checkpoints", "A", "orchestrator.md"), a)
        self.assertIn(os.path.join("checkpoints", "B", "orchestrator.md"), b)
        self.assertIsNone(self.call(sid="A", now=NOW + 1), "once per agent")
        sub = self.text(self.call(sid="A", aid="x1"))
        self.assertIn(os.path.join("checkpoints", "A", "x1.md"), sub)

    def test_auto_ack_by_checkpoint_mtime(self):
        self.reading(93)
        self.assertIsNotNone(self.call(aid="k1"))
        for i in range(1, 4):
            self.assertIsNone(self.call(aid="k1", now=NOW + i))
        self.checkpoint("S1", "k1.md", "Unit: a\nStatus: in-progress\n")
        for i in range(4, 19):
            self.assertIsNone(self.call(aid="k1", now=NOW + i), "acknowledged by a newer checkpoint")
        state = ug.read_json(os.path.join(self.root, ".agent-local", "usage", "active", "S1__k1.json"))
        self.assertTrue(next(iter(state["windows"].values()))["acked"])

    def test_old_checkpoint_does_not_count_as_ack(self):
        self.reading(93)
        self.checkpoint("S1", "k1.md", "Unit: a\nStatus: in-progress\n", age=3600)
        self.assertIsNotNone(self.call(aid="k1"))
        got = [self.call(aid="k1", now=NOW + i) for i in range(1, 7)]
        self.assertIsNotNone(got[-1], "re-noticed after 6 calls without a new checkpoint")

    def test_renotice_cadence_and_cap(self):
        self.reading(93)
        noticed = []
        for i in range(0, 60):
            if self.call(aid="k2", now=NOW + i):
                noticed.append(i)
        self.assertEqual(noticed, [0, 6, 12], "first call, then every 6 own calls, at most 3 in the window")

    def test_cadence_is_configurable_and_main_counts_its_own_calls(self):
        Path(self.root, ".claude", "hooks").mkdir(parents=True)
        Path(self.root, ".claude", "hooks", "usage_guard.json").write_text(
            json.dumps({"threshold": 80, "renotice_after_calls": 2, "max_notices": 2}), encoding="utf-8")
        self.reading(85)
        got = [i for i in range(10) if self.call(now=NOW + i)]
        self.assertEqual(got, [0, 2])
        self.reading(75)
        self.assertIsNone(self.call(sid="Z"))

    def test_new_window_resets_state_and_elapsed_window_is_silent(self):
        self.reading(95)
        self.assertIsNotNone(self.call(aid="w1"))
        self.assertIsNone(self.call(aid="w1", now=NOW + 1))
        later = NOW + 6 * 3600
        self.reading(95, read_at=later - 1, resets_at=later + 3 * 3600, window="5h-next")
        self.assertIsNotNone(self.call(aid="w1", now=later), "a new window re-arms the agent")
        self.reading(95, read_at=NOW, resets_at=NOW + 10)
        self.assertIsNone(self.call(aid="w9", now=NOW + 20), "an elapsed window never triggers a notice")

    def test_subagent_start_notice_then_ack_and_handback_tool_skipped(self):
        self.reading(60)
        self.assertIsNone(self.call("SubagentStart", aid="s1"))
        self.reading(91)
        text = self.text(self.call("SubagentStart", aid="s2"))
        self.assertIn("first action", text)
        self.assertIn("s2.md", text)
        self.assertIsNone(self.call(aid="s2", now=NOW + 1), "the start notice counts as the first notice")
        self.checkpoint("S1", "s2.md", "Unit: a\nStatus: in-progress\n")
        for i in range(2, 16):
            self.assertIsNone(self.call(aid="s2", now=NOW + i))
        self.assertIsNone(self.call(aid="s3", tool="SubagentHandback"), "no notice at hand-back")

    def test_main_notice_lists_in_flight_subagents_not_finished_ones(self):
        self.reading(50)
        self.call(aid="liveagent1", atype="reviewer")
        self.call(aid="doneagent2", atype="scout")
        self.call("SubagentStop", aid="doneagent2")
        self.reading(95, read_at=NOW + 1)
        text = self.text(self.call(now=NOW + 2))
        self.assertIn("liveagen", text)
        self.assertNotIn("doneagen", text)

    def test_disabled_config(self):
        self.reading(99)
        Path(self.root, ".agent-local", "usage").mkdir(parents=True)
        Path(self.root, ".agent-local", "usage", "config.json").write_text('{"enabled": false}', encoding="utf-8")
        self.assertIsNone(self.call())


def agent_def(root, name, tools=None, block=False):
    """A project agent definition; `tools` None omits the line, a list is written flow style (or as a block list)."""
    path = Path(root, ".claude", "agents", name + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---", f"name: {name}", "model: x"]
    if tools is not None:
        lines += ["tools:"] + [f"  - {t}" for t in tools] if block else [f"tools: {', '.join(tools)}"]
    lines += ["---", "", "body"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class ReadOnlyTests(GuardCase):
    def test_classification_of_definitions(self):
        cases = [("scout", ["Read", "Grep", "Glob"], True), ("reviewer", ["Read", "Grep", "Glob", "Bash"], True),
                 ("writer", ["Read", "Edit", "Bash"], False), ("maker", ["Write"], False), ("nb", ["Read", "NotebookEdit"], False),
                 ("scoped", ["Read", "Edit(src/**)"], False), ("lower", ["read", "write"], False)]
        for name, tools, want in cases:
            for block in (False, True):
                with self.subTest(name=name, block=block):
                    agent_def(self.root, name, tools, block)
                    self.assertEqual(ug.read_only_agent(self.root, name), want)
        agent_def(self.root, "inherits")  # no tools line: every tool, so it can write
        self.assertFalse(ug.read_only_agent(self.root, "inherits"))
        self.assertFalse(ug.read_only_agent(self.root, "no-such-file"), "unknown custom type is treated as writing")
        self.assertFalse(ug.read_only_agent(self.root, None))

    def test_builtin_explore_and_plan_unless_a_project_file_gives_write_tools(self):
        self.assertTrue(ug.read_only_agent(self.root, "Explore"))
        self.assertTrue(ug.read_only_agent(self.root, "Plan"))
        agent_def(self.root, "Plan", ["Read", "Write"])
        self.assertFalse(ug.read_only_agent(self.root, "Plan"))
        agent_def(self.root, "Explore", ["Read", "Grep"])
        self.assertTrue(ug.read_only_agent(self.root, "Explore"))
        agent_def(self.root, "Explore")  # a project override without a tools line inherits all tools
        self.assertFalse(ug.read_only_agent(self.root, "Explore"))

    def test_shipped_agent_presets(self):
        repo = str(HOOKS.parent.parent)
        for name, want in (("scout", True), ("Explore", True), ("reviewer", True), ("verifier", True),
                           ("sonnet-high-lean", False), ("sonnet-high", False), ("opus-high", False)):
            with self.subTest(name):
                self.assertEqual(ug.read_only_agent(repo, name), want)

    def test_read_only_agent_gets_no_notice_at_start_or_later(self):
        self.reading(97)
        agent_def(self.root, "scout", ["Read", "Grep", "Glob"])
        self.assertIsNone(self.call("SubagentStart", aid="r1", atype="scout"))
        for i in range(30):
            self.assertIsNone(self.call(aid="r1", atype="scout", now=NOW + i))
        self.assertIsNone(self.call("SubagentStart", aid="r2", atype="Explore"))
        self.assertIsNone(self.call(aid="r2", atype="Plan"))
        state = ug.read_json(os.path.join(self.root, ".agent-local", "usage", "active", "S1__r1.json"))
        self.assertEqual(state["windows"], {}, "no window state for an agent that cannot be noticed")

    def test_writing_agent_and_main_are_still_noticed(self):
        self.reading(97)
        agent_def(self.root, "worker", ["Read", "Edit", "Bash"])
        self.assertIn("first action", self.text(self.call("SubagentStart", aid="w1", atype="worker")))
        self.assertIn("w2.md", self.text(self.call(aid="w2", atype="worker")))
        self.assertIn("w3.md", self.text(self.call(aid="w3", atype="general-purpose")))
        self.assertIn("orchestrator.md", self.text(self.call(atype="scout")), "main is never read-only")

    def test_definition_lookup_cannot_escape_the_agents_folder(self):
        self.assertFalse(ug.read_only_agent(self.root, "../../outside"))


class RefreshTests(GuardCase):
    def setUp(self):
        super().setUp()
        self.reading(93)

    def acked_agent(self, aid="e1", **kw):
        self.assertIsNotNone(self.call(aid=aid, **kw))
        path = self.checkpoint("S1", aid + ".md", "Unit: a\nStatus: in-progress\nDone: none\n")
        self.assertIsNone(self.call(aid=aid, now=NOW + 1, **kw), "the ack call")
        return path

    def calls(self, n, start, **kw):
        return [i for i in range(start, start + n) if self.call(now=NOW + i, **kw)]

    def test_refresh_line_after_n_calls_then_every_n_up_to_the_cap(self):
        path = self.acked_agent()
        outs = []
        for i in range(2, 200):
            out = self.call(aid="e1", now=NOW + i)
            if out:
                outs.append((i, self.text(out)))
        self.assertEqual([i for i, _ in outs], [16, 31, 46, 61, 76], "every 15 own calls, at most 5")
        want = f"[usage guard] Update your checkpoint {path} (Done, Checks, Next step) if it changed."
        self.assertEqual({t for _, t in outs}, {want})
        self.assertLess(len(want) - len(str(path)), 100)

    def test_counter_resets_when_the_checkpoint_changes(self):
        path = self.acked_agent()
        self.assertEqual(self.calls(10, 2, aid="e1"), [])
        t = time.time() + 50
        os.utime(path, (t, t))
        self.assertEqual(self.calls(1, 12, aid="e1"), [], "the change is seen, the counter restarts")
        self.assertEqual(self.calls(14, 13, aid="e1"), [])
        self.assertEqual(self.calls(1, 27, aid="e1"), [27])

    def test_main_is_refreshed_and_config_keys_apply(self):
        Path(self.root, ".claude", "hooks").mkdir(parents=True)
        Path(self.root, ".claude", "hooks", "usage_guard.json").write_text(
            json.dumps({"refresh_after_calls": 3, "max_refreshes": 2}), encoding="utf-8")
        self.assertIsNotNone(self.call())
        self.checkpoint("S1", "orchestrator.md", "Unit: a\nStatus: in-progress\n")
        self.assertIsNone(self.call(now=NOW + 1))
        got = self.calls(20, 2)
        self.assertEqual(got, [4, 7], "every 3 own calls, capped at 2")

    def test_max_refreshes_zero_disables_refresh_and_commit_lines(self):
        Path(self.root, ".claude", "hooks").mkdir(parents=True)
        Path(self.root, ".claude", "hooks", "usage_guard.json").write_text(
            json.dumps({"refresh_after_calls": 1, "max_refreshes": 0}), encoding="utf-8")
        self.assertIsNotNone(self.call())
        self.checkpoint("S1", "orchestrator.md", "Unit: a\nStatus: in-progress\n")
        self.assertEqual(self.calls(10, 1), [])
        self.assertIsNone(self.call(now=NOW + 20, tool_input={"command": "git commit -m x"}))

    def test_bad_config_values_fall_back_to_defaults(self):
        Path(self.root, ".claude", "hooks").mkdir(parents=True)
        Path(self.root, ".claude", "hooks", "usage_guard.json").write_text(
            json.dumps({"refresh_after_calls": 0, "max_refreshes": -1}), encoding="utf-8")
        cfg = ug.load_config(self.root)
        self.assertEqual((cfg["refresh_after_calls"], cfg["max_refreshes"]), (15, 5))

    def test_no_refresh_before_acknowledgement_below_threshold_or_for_read_only(self):
        self.assertIsNotNone(self.call(aid="u1"))
        self.assertEqual([i for i in range(1, 6) if self.call(aid="u1", now=NOW + i)], [], "no checkpoint yet: no refresh line")
        self.reading(50, read_at=NOW + 10)
        self.checkpoint("S1", "u1.md", "Unit: a\nStatus: in-progress\n")
        self.assertEqual([i for i in range(11, 60) if self.call(aid="u1", now=NOW + i)], [], "below the threshold")
        agent_def(self.root, "scout", ["Read"])
        self.reading(95, read_at=NOW + 100)
        self.checkpoint("S1", "ro.md", "Unit: a\nStatus: in-progress\n")
        self.assertEqual([i for i in range(100, 160) if self.call(aid="ro", atype="scout", now=NOW + i)], [])

    def test_new_window_starts_fresh_refresh_budget(self):
        self.acked_agent()
        self.assertEqual(len(self.calls(80, 2, aid="e1")), 5)
        later = NOW + 6 * 3600
        self.reading(95, read_at=later - 1, resets_at=later + 3 * 3600, window="5h-next")
        self.assertIsNotNone(self.call(aid="e1", now=later), "new window: noticed again")


class CommitLineTests(GuardCase):
    CMD = {"command": "git add -A && git commit -m \"unit A\""}

    def setUp(self):
        super().setUp()
        self.reading(93)

    def test_commit_after_the_notice_asks_to_record_it(self):
        self.assertIn("orchestrator.md", self.text(self.call()))
        self.checkpoint("S1", "orchestrator.md", "Unit: a\nStatus: in-progress\n")
        self.assertIsNone(self.call(now=NOW + 1))
        for tool in ("Bash", "PowerShell"):
            with self.subTest(tool):
                text = self.text(self.call(now=NOW + 2, tool=tool, tool_input=self.CMD))
                self.assertIn("record the new commit hash and unit status", text)
                self.assertIn(os.path.join("S1", "orchestrator.md"), text)
                self.assertLess(len(text), 200)
        self.assertIsNone(self.call(now=NOW + 3, tool_input={"command": "git status && git log --oneline"}))
        self.assertIsNone(self.call(now=NOW + 3, tool="Read", tool_input=self.CMD), "only shell tools count")
        self.assertIsNone(self.call(now=NOW + 3, tool_input={"command": 5}))
        self.assertIsNone(self.call(now=NOW + 3, tool_input="git commit"))
        self.assertIsNone(self.call(now=NOW + 3))

    def test_commit_before_the_first_notice_or_below_threshold_or_by_a_subagent_is_silent(self):
        self.reading(50)
        self.assertIsNone(self.call(tool_input=self.CMD), "below the threshold")
        self.reading(93, read_at=NOW + 1)
        self.assertNotIn("Commit made", self.text(self.call(now=NOW + 2, tool_input=self.CMD)), "this call is the notice")
        out = self.call(aid="sub2", now=NOW + 4, tool_input=self.CMD)
        self.assertNotIn("Commit made", self.text(out), "a subagent gets its normal notice only")
        self.checkpoint("S1", "sub2.md", "Unit: a\nStatus: in-progress\n")
        self.assertIsNone(self.call(aid="sub2", now=NOW + 5, tool_input=self.CMD))

    def test_commit_lines_count_against_max_refreshes_also_before_the_ack(self):
        Path(self.root, ".claude", "hooks").mkdir(parents=True)
        Path(self.root, ".claude", "hooks", "usage_guard.json").write_text(json.dumps({"max_refreshes": 2}), encoding="utf-8")
        self.assertIsNotNone(self.call())
        got = [i for i in range(1, 5) if self.call(now=NOW + i, tool_input=self.CMD)]
        self.assertEqual(got, [1, 2], "no checkpoint yet; the cap still applies")

    def test_commit_after_ack_replaces_the_refresh_line_and_resets_the_counter(self):
        self.assertIsNotNone(self.call())
        self.checkpoint("S1", "orchestrator.md", "Unit: a\nStatus: in-progress\n")
        self.assertIsNone(self.call(now=NOW + 1))
        for i in range(2, 15):
            self.assertIsNone(self.call(now=NOW + i))
        text = self.text(self.call(now=NOW + 15, tool_input=self.CMD))  # the 14th call since the ack: one line only
        self.assertEqual(text.count("[usage guard]"), 1)
        self.assertIn("commit", text)
        self.assertEqual([i for i in range(16, 30) if self.call(now=NOW + i)], [], "counter restarted by the commit line")
        self.assertIn("Update your checkpoint", self.text(self.call(now=NOW + 30)))


class ResumeTests(GuardCase):
    UNFINISHED = "Unit: u1\nStatus: accepted\nDone: a.py abc123\n\nUnit: u2\nStatus: in-progress\nNext step: run checks\n"

    def setUp(self):
        super().setUp()
        self.reading(10)

    def test_resume_notice_once_per_session_across_events(self):
        self.checkpoint("OLDSESSION", "orchestrator.md", self.UNFINISHED, age=3600)
        text = self.text(self.call("SessionStart", sid="NEW", source="startup"))
        self.assertIn("orchestrator.md (1 unfinished)", text)
        self.assertIn("not re-verified", text)
        self.assertEqual(self.text(self.call("SessionStart", sid="NEW")), text, "SessionStart resets (compact/resume)")
        self.assertIsNone(self.call("UserPromptSubmit", sid="NEW", now=NOW + 1))
        self.assertIsNone(self.call(sid="NEW", now=NOW + 2))

    def test_first_prompt_or_tool_call_covers_missing_session_start(self):
        self.checkpoint("OLDSESSION", "k.md", "Unit: x\nStatus: not-started\n", age=60)
        self.assertIn("k.md", self.text(self.call("UserPromptSubmit", sid="NEW")))
        self.assertIsNone(self.call(sid="NEW", now=NOW + 1))
        self.assertIn("k.md", self.text(self.call(sid="OTHER", now=NOW + 2)), "another session is told once, too")
        self.assertIsNone(self.call(sid="OTHER", now=NOW + 3))

    def test_ignored_cases(self):
        self.checkpoint("A", "accepted.md", "Unit: x\nStatus: accepted\nDone: abc\n")
        self.checkpoint("B", "old.md", self.UNFINISHED, age=25 * 3600)
        self.assertIsNone(self.call("SessionStart", sid="NEW"))
        self.checkpoint("C", "live.md", self.UNFINISHED, age=10)
        self.call(sid="C", aid="agent1", now=NOW - 10)  # session C works right now
        self.assertIsNone(self.call("SessionStart", sid="NEW2", now=NOW), "a live session's checkpoints are not a run to resume")
        self.assertIsNone(self.call("SubagentStart", sid="NEW3", aid="sub"), "subagents get no resume notice")

    def test_own_checkpoints_listed_after_compact_and_malformed_counts_as_unfinished(self):
        self.checkpoint("ME", "orchestrator.md", "just notes, no fields\n")
        self.call(sid="ME", now=NOW - 5)
        self.assertIn("ME", self.text(self.call("SessionStart", sid="ME", source="compact")))

    def test_only_a_single_accepted_value_counts_as_finished(self):
        for name, body, listed in (
                ("template.md", "Unit: x\nStatus: accepted | in-progress | not-started\n", True),
                ("unknown.md", "Unit: x\nStatus: accepted\n\nUnit: y\nStatus: done\n", True),
                ("decorated.md", "- **Status:** **accepted**\n\n> Status: Accepted\n", False),
                ("trailing.md", "Unit: x\nStatus: accepted, tests pass\n", True),
                ("empty.md", "Unit: x\nStatus:\n", True)):
            with self.subTest(name):
                self.checkpoint("OLD", name, body, age=60)
                found = [p for _, p, _ in ug.unfinished_checkpoints(self.root, time.time()) if p.endswith("/" + name)]
                self.assertEqual(bool(found), listed)

    def test_finished_subagent_checkpoints_are_annotated_and_orchestrator_is_first(self):
        self.checkpoint("OLD", "orchestrator.md", self.UNFINISHED, age=7200)
        self.checkpoint("OLD", "fin1.md", "Unit: f\nStatus: in-progress\n", age=60)
        self.checkpoint("OLD", "run1.md", "Unit: r\nStatus: in-progress\n", age=50)
        self.checkpoint("OLD", "gone1.md", "Unit: g\nStatus: in-progress\n", age=40)  # its state was pruned
        for aid in ("fin1", "run1"):
            self.call(aid=aid, sid="OLD", now=NOW - 2000)
        self.call("SubagentStop", sid="OLD", aid="fin1", now=NOW - 1990)
        text = self.text(self.call("SessionStart", sid="NEW"))
        listed = text.split("(younger than 24 h): ", 1)[1].split(". If they belong", 1)[0]
        listed = re.split(r"; (?=\.agent-local)", listed)
        self.assertEqual(len(listed), 4)
        self.assertTrue(listed[0].startswith(".agent-local/checkpoints/OLD/orchestrator.md"), listed)
        self.assertNotIn("agent finished", listed[0])
        finished = " (agent finished; its final state is in orchestrator.md and git)"
        by = {x.split(" ")[0].rsplit("/", 1)[1]: x for x in listed}
        self.assertTrue(by["fin1.md"].endswith("(1 unfinished)" + finished), by["fin1.md"])
        self.assertNotIn("agent finished", by["run1.md"])
        self.assertNotIn("agent finished", by["gone1.md"])

    def test_a_resumed_agent_is_not_annotated_and_the_cap_on_listed_paths_stays(self):
        for i in range(9):
            self.checkpoint("OLD", f"a{i}.md", "Unit: x\nStatus: in-progress\n", age=60 + i)
        self.checkpoint("OLD", "orchestrator.md", self.UNFINISHED, age=9000)
        self.call(aid="a0", sid="OLD", now=NOW - 2000)
        self.call("SubagentStop", sid="OLD", aid="a0", now=NOW - 1990)
        self.call(aid="a0", sid="OLD", now=NOW - 1980)  # it works again: no longer finished
        self.assertFalse(ug.agent_finished(self.root, ".agent-local/checkpoints/OLD/a0.md"))
        text = self.text(self.call("SessionStart", sid="NEW"))
        listed = text.split("(younger than 24 h): ", 1)[1].split(". If they belong", 1)[0]
        listed = re.split(r"; (?=\.agent-local)", listed)
        self.assertEqual(len(listed), 6)
        self.assertIn("OLD/orchestrator.md", listed[0])
        self.assertNotIn("agent finished", text)

    def test_requires_reading_source_and_prunes_old_state(self):
        old = os.path.join(self.root, ".agent-local", "usage", "active", "OLD__main.json")
        os.makedirs(os.path.dirname(old))
        Path(old).write_text("{}", encoding="utf-8")
        t = time.time() - 3 * 86400
        os.utime(old, (t, t))
        self.call("SessionStart", sid="NEW", now=time.time())
        self.assertFalse(os.path.exists(old))


class ProcessTests(GuardCase):
    """Real hook processes: parallel calls of one agent and the command registered in .claude/settings.json."""

    def project_copy(self):
        root = Path(self.temp.name, "proj")
        hooks = root / ".claude" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        shutil.copy(HOOKS / "usage_guard.py", hooks / "usage_guard.py")
        return root, hooks / "usage_guard.py"

    def run_parallel(self, payload, n=6):
        root, script = self.project_copy()
        env = {**os.environ, "AGENT_USAGE_HOME": self.home}
        procs = [subprocess.Popen([sys.executable, "-B", "-I", "-S", str(script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env, cwd=self.temp.name) for _ in range(n)]
        time.sleep(0.6)  # let every interpreter start and block on stdin, then release them together
        for p in procs:
            p.stdin.write(payload)
            p.stdin.close()
        results = []
        for p in procs:
            out, err = p.communicate()
            results.append((out, err, p.returncode))
        self.assertEqual([(r[1], r[2]) for r in results], [("", 0)] * n)
        return root, [r[0] for r in results if r[0]]

    def test_parallel_calls_of_one_agent_give_exactly_one_limit_notice(self):
        t = time.time()
        self.reading(96, read_at=t - 5, resets_at=t + 3 * 3600)
        for attempt in range(3):
            sid = f"P{attempt}"
            _, outs = self.run_parallel(json.dumps({"hook_event_name": "PostToolUse", "session_id": sid, "tool_name": "Bash",
                                                    "agent_id": "ag1", "agent_type": "scout"}))
            self.assertEqual(len(outs), 1, outs)
            self.assertIn("ag1.md", json.loads(outs[0])["hookSpecificOutput"]["additionalContext"])

    def test_parallel_calls_of_the_main_agent_give_exactly_one_resume_notice(self):
        t = time.time()
        self.reading(10, read_at=t - 5, resets_at=t + 3 * 3600)
        old = Path(self.temp.name, "proj", ".agent-local", "checkpoints", "OLD", "orchestrator.md")
        old.parent.mkdir(parents=True)
        old.write_text("Unit: u\nStatus: in-progress\n", encoding="utf-8")
        _, outs = self.run_parallel(json.dumps({"hook_event_name": "PostToolUse", "session_id": "NEW", "tool_name": "Bash"}))
        self.assertEqual(len(outs), 1, outs)
        self.assertIn("Unfinished checkpoints", outs[0])

    def settings_command(self):
        hooks = json.loads((HOOKS.parent / "settings.json").read_text(encoding="utf-8"))["hooks"]
        commands = {h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]}
        self.assertEqual(len(commands), 1, "one identical command for every event")
        return commands.pop()

    def run_settings_command(self, python_works, python3_works):
        sh = shutil.which("sh") or shutil.which("bash")
        if not sh:
            self.skipTest("no POSIX shell")
        root, _ = self.project_copy()
        fake = Path(self.temp.name, "fakebin")
        fake.mkdir()
        broken = "#!/bin/sh\necho 'Python was not found; run without arguments to install'\necho stub >&2\nexit 9\n"
        real = f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n'
        for name, works in (("python", python_works), ("python3", python3_works)):
            with open(fake / name, "w", encoding="utf-8", newline="\n") as f:
                f.write(real if works else broken)
            os.chmod(fake / name, 0o755)
        t = time.time()
        self.reading(96, read_at=t - 5, resets_at=t + 3 * 3600)
        env = {**os.environ, "AGENT_USAGE_HOME": self.home, "CLAUDE_PROJECT_DIR": root.as_posix(),
               "PATH": str(fake) + os.pathsep + os.environ["PATH"]}
        payload = json.dumps({"hook_event_name": "PostToolUse", "session_id": "SH", "tool_name": "Bash", "agent_id": "a9"})
        return subprocess.run([sh, "-c", self.settings_command()], input=payload, capture_output=True, text=True, env=env)

    def test_registered_command_falls_back_to_python3_and_never_fails_loudly(self):
        for python_works, python3_works, want_notice in ((True, False, True), (False, True, True), (False, False, False)):
            with self.subTest(python=python_works, python3=python3_works):
                done = self.run_settings_command(python_works, python3_works)
                self.assertEqual((done.returncode, done.stderr), (0, ""))
                if want_notice:
                    self.assertIn("a9.md", json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"])
                else:
                    self.assertEqual(done.stdout, "")
                shutil.rmtree(Path(self.temp.name, "proj"), ignore_errors=True)
                shutil.rmtree(Path(self.temp.name, "fakebin"), ignore_errors=True)


class SilenceTests(GuardCase):
    def test_non_windows_and_missing_venv_are_silent_and_leave_no_state(self):
        self.assertIsNone(self.call(windows=False))
        self.assertIsNone(self.call(windows=True))  # no venv, no reading
        self.assertFalse(os.path.exists(os.path.join(self.root, ".agent-local", "usage", "active")))
        self.assertEqual(self.spawned, [])

    def test_reading_without_runnable_reader_still_notifies_and_never_spawns(self):
        self.reading(97, read_at=NOW - 5000)
        self.assertIsNotNone(self.call(windows=False))
        self.assertEqual(self.spawned, [])

    def test_malformed_inputs(self):
        self.reading(99)
        for data in ({}, {"hook_event_name": "PostToolUse"}, {"hook_event_name": "Nope", "session_id": "s"},
                     {"hook_event_name": "PostToolUse", "session_id": 5}, {"hook_event_name": "PostToolUse", "session_id": ""}):
            with self.subTest(data):
                self.assertIsNone(ug.handle(data, self.root, self.home, now=NOW, windows=True))

    def test_script_process_is_silent_on_garbage_and_emits_valid_json(self):
        root = Path(self.temp.name, "proj")
        hooks = root / ".claude" / "hooks"
        hooks.mkdir(parents=True)
        (hooks / "usage_guard.py").write_text((HOOKS / "usage_guard.py").read_text(encoding="utf-8"), encoding="utf-8")
        env = {**os.environ, "AGENT_USAGE_HOME": self.home}
        run = lambda stdin: subprocess.run([sys.executable, "-I", "-S", str(hooks / "usage_guard.py")], input=stdin,
                                           capture_output=True, text=True, env=env, cwd=self.temp.name)
        for bad in ("", "not json", "[1,2]", '{"hook_event_name": "PostToolUse"}', "\xff"):
            done = run(bad)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""), bad)
        t = time.time()
        self.reading(96, read_at=t - 5, resets_at=t + 3 * 3600)
        done = run(json.dumps({"hook_event_name": "PostToolUse", "session_id": "S9", "tool_name": "Bash",
                               "agent_id": "ag1", "agent_type": "scout"}))
        self.assertEqual(done.returncode, 0)
        out = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        self.assertIn("ag1.md", out["additionalContext"])
        self.assertTrue((root / ".agent-local" / "usage" / "active" / "S9__ag1.json").exists())


def codex_line(pct, resets_at, at, window=300, key="primary"):
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(at))
    limits = {"primary": None, "secondary": None, "limit_id": "codex"}
    limits[key] = {"used_percent": pct, "window_minutes": window, "resets_at": resets_at}
    return json.dumps({"timestamp": stamp, "type": "event_msg",
                       "payload": {"type": "token_count", "info": None, "rate_limits": limits}})


class CodexTests(GuardCase):
    """`--client codex`: readings from Codex session logs, `.codex/agents` read-only rule, transcript-based subagents."""

    def setUp(self):
        super().setUp()
        self.chome = os.path.join(self.temp.name, "codex-home")
        self.day = Path(self.chome, "sessions", time.strftime("%Y/%m/%d", time.localtime(NOW)))
        self.day.mkdir(parents=True)
        self.main_log = self.day / "rollout-main.jsonl"

    def log_reading(self, pct, path=None, at=NOW - 30, resets_at=RESET, **kw):
        path = Path(path or self.main_log)
        with path.open("a", encoding="utf-8") as f:
            f.write('{"type":"session_meta"}\n' + codex_line(pct, resets_at, at, **kw) + "\n")
        return str(path)

    def ccall(self, event="PostToolUse", sid="C1", aid=None, atype=None, transcript=None, tool="Bash", **extra):
        data = {"hook_event_name": event, "session_id": sid, "tool_name": tool, **extra}
        if transcript:
            data["transcript_path"] = str(transcript)
        if aid:
            data.update(agent_id=aid, agent_type=atype or "default")
        return ug.handle(data, self.root, self.home, now=NOW, spawn=lambda *a: self.spawned.append(a), windows=True,
                         hooks_dir=str(HOOKS), client="codex", chome=self.chome)

    def test_reading_from_newest_token_count(self):
        self.log_reading(50, at=NOW - 600)
        self.log_reading(93, at=NOW - 60)
        r = ug.codex_reading({}, self.chome, NOW)
        self.assertEqual((r["pct"], r["resets_at"], r["source"]), (93.0, float(RESET), "codex-log"))

    def test_only_five_hour_window_and_fresh_readings_count(self):
        self.log_reading(99, window=10080)
        self.assertIsNone(ug.codex_reading({}, self.chome, NOW))
        self.log_reading(95, key="secondary")
        self.assertEqual(ug.codex_reading({}, self.chome, NOW)["pct"], 95.0)
        self.assertIsNone(ug.codex_reading({}, self.chome, NOW + ug.CODEX_MAX_AGE + 100))

    def test_no_log_is_silent_and_never_spawns(self):
        self.assertIsNone(self.ccall())
        self.assertEqual(self.spawned, [])
        self.assertFalse(os.path.exists(os.path.join(self.root, ".agent-local", "usage", "active")))

    def test_main_notice_and_codex_reading_ignores_claude_reading(self):
        self.reading(99)  # a Claude reading is another account and must not count for Codex
        self.log_reading(40)
        self.assertIsNone(self.ccall())
        self.log_reading(92)
        self.assertIn("orchestrator.md", self.text(self.ccall()))
        self.assertEqual(self.spawned, [])

    def test_subagent_with_agent_id_gets_own_checkpoint(self):
        self.log_reading(95)
        out = self.text(self.ccall("SubagentStart", aid="a1", atype="sol_medium"))
        self.assertIn(os.path.join("C1", "a1.md"), out)

    def test_other_transcript_without_agent_id_is_a_subagent(self):
        self.log_reading(95)
        sub = self.day / "rollout-sub.jsonl"
        self.log_reading(95, path=sub)
        self.ccall("SessionStart", transcript=self.main_log)
        self.assertIn("orchestrator.md", self.text(self.ccall(transcript=self.main_log)))
        out = self.text(self.ccall(transcript=sub))
        self.assertIn(os.path.join("C1", "t-rollout-sub.md"), out)
        self.assertNotIn("orchestrator.md", out)

    def test_read_only_codex_agents_are_silent(self):
        self.log_reading(95)
        d = Path(self.root, ".codex", "agents")
        d.mkdir(parents=True)
        (d / "rev.toml").write_text('name = "reviewer"\ndescription = "Tier 2 read-only reviewer."\n', encoding="utf-8")
        (d / "w.toml").write_text('name = "worker2"\ndescription = "Tier 2 worker."\n', encoding="utf-8")
        self.assertIsNone(self.ccall("SubagentStart", aid="r1", atype="reviewer"))
        self.assertIsNone(self.ccall("SubagentStart", aid="e1", atype="explorer"))  # built-in, no project file
        self.assertIsNotNone(self.ccall("SubagentStart", aid="w1", atype="worker2"))
        self.assertIsNotNone(self.ccall("SubagentStart", aid="d1", atype="default"))
        (d / "explorer.toml").write_text('name = "explorer"\ndescription = "Writes things."\n', encoding="utf-8")
        self.assertIsNotNone(self.ccall("SubagentStart", aid="e2", atype="explorer"))

    def test_commit_line_for_argv_command(self):
        self.log_reading(95)
        self.ccall()
        Path(ug.checkpoint_path(self.root, "C1", None)).parent.mkdir(parents=True, exist_ok=True)
        out = self.ccall(tool="shell", tool_input={"command": ["bash", "-lc", "git commit -m x"]})
        self.assertIn("Commit made", self.text(out))

    def test_project_agents_are_read_only_by_description(self):
        root = HOOKS.parent.parent
        for name in ("reviewer", "verifier", "scout", "explorer"):
            self.assertTrue(ug.read_only_agent(str(root), name, "codex"), name)
        for name in ("luna_max", "sol_medium", "sol_medium_lean", "sol_high", "astra_high"):
            self.assertFalse(ug.read_only_agent(str(root), name, "codex"), name)


if __name__ == "__main__":
    unittest.main()
