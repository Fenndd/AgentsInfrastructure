"""Tests for the content-free usage summarizer, using synthetic logs only."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

import usage_summary as summary

SECRET = "SYNTHETIC-PROMPT-TEXT-must-not-appear"
SECRET_PATH = "C:/synthetic/private/notes.txt"


def assistant(request, message, model, minute, tokens, content=(), **extra):
    usage = dict(zip(summary.TOKEN_FIELDS, tokens))
    return {
        "type": "assistant", "requestId": request, "timestamp": f"2026-01-01T10:{minute:02d}:00Z",
        "message": {"id": message, "model": model, "usage": usage, "content": list(content)},
        **extra,
    }


def tool_use(tool_id, name, payload):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": payload}


def tool_result(tool_id, text, error=False):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": error}]}}


class UsageSummaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        read = {"file_path": SECRET_PATH}
        self.write("session.jsonl", [
            {"type": "user", "message": {"content": SECRET}},
            # Streaming writes the same request several times; the last has final output.
            assistant("r1", "m1", "claude-sonnet-5-5", 0, (2, 1000, 0, 5), [tool_use("t1", "Read", read)]),
            assistant("r1", "m1", "claude-sonnet-5-5", 0, (2, 1000, 0, 50), [tool_use("t1", "Read", read)]),
            tool_result("t1", "x" * 100),
            assistant("r2", "m2", "claude-sonnet-5-5", 10, (1, 10, 1000, 20), [tool_use("t2", "Read", read)]),
            tool_result("t2", SECRET, error=True),
            assistant("r3", "m3", "<synthetic>", 11, (0, 0, 0, 0), isApiErrorMessage=True, error="rate_limit",
                      quotaLimits={"status": "rejected", "rateLimitType": "five_hour", "resetsAt": 1767272400}),
            assistant("r6", "m6", "<synthetic>", 12, (0, 0, 0, 0), isApiErrorMessage=True, error="rate_limit",
                      quotaLimits={"status": "rejected", "rateLimitType": "five_hour", "resetsAt": 1767272400}),
        ], malformed=True)
        self.write("session/subagents/agent-a.jsonl", [
            assistant("r4", "m4", "claude-haiku-5-5", 45, (1, 200, 300, 7)),
        ])
        (self.root / "session/subagents/agent-a.meta.json").write_text(
            json.dumps({"agentType": "haiku-high", "model": "claude-haiku-5-5", "description": SECRET}), encoding="utf-8")
        self.write("session/subagents/workflows/wf_abc/agent-b.jsonl", [
            assistant("r5", "m5", "claude-sonnet-5-5", 46, (1, 0, 2000, 3)),
        ])
        self.write("session/subagents/workflows/wf_abc/journal.jsonl", [
            assistant("rj", "mj", "claude-sonnet-5-5", 46, (9, 9, 9, 9)),
        ])

    def write(self, name, rows, malformed=False):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(row) for row in rows] + (["{not json"] if malformed else [])
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def result(self, minutes=30):
        return summary.summarize([self.root], minutes)

    def test_deduplicates_streamed_entries_and_separates_api_errors(self):
        scope = self.result()["scope"]
        self.assertEqual(scope["unique_requests"], 4)
        self.assertEqual(scope["duplicate_entries"], 1)
        self.assertEqual(scope["api_error_responses"], 2)
        self.assertEqual(scope["malformed_lines"], 1)
        self.assertEqual(scope["log_files"], 3, "workflow journal files are not request logs")

    def test_totals_use_final_streamed_usage(self):
        result = self.result()
        totals = result["totals"]
        self.assertEqual(totals["output_tokens"], 50 + 20 + 7 + 3)
        self.assertEqual(totals["cache_read_input_tokens"], 3300)
        self.assertEqual(result["by_model"]["claude-haiku-5-5"]["requests"], 1)

    def test_attributes_sources_fan_out_and_presets(self):
        result = self.result()
        self.assertEqual({k: v["requests"] for k, v in result["by_source"].items()},
                         {"top_level": 2, "subagent": 1, "workflow_agent": 1})
        self.assertEqual(result["workflow_fan_out"], {"workflows": 1, "agents_per_workflow": [1], "requests_per_workflow": [1]})
        self.assertEqual(result["subagent_presets"], {"haiku-high|claude-haiku-5-5": 1})
        self.assertEqual(result["requests_by_source_and_model"]["subagent|claude-haiku-5-5"], 1)

    def test_tools_repeated_reads_and_limits(self):
        result = self.result()
        self.assertEqual(result["tools"]["Read"], {"calls": 2, "result_bytes": 100 + len(SECRET), "errors": 1})
        self.assertEqual(result["repeated_identical_reads"], 1)
        # Two refused responses in the same limit window: two events, one window.
        self.assertEqual(result["rate_limit_status_labels"], {"five_hour:rejected": 2})
        self.assertEqual(result["api_error_labels"], {"top_level:rate_limit": 2})
        self.assertEqual(result["rate_limit_windows_hit"], {"five_hour": 1})

    def test_context_and_peak_window(self):
        result = self.result(30)
        self.assertEqual(result["context_tokens_per_request"]["max"], 2001)
        self.assertEqual(result["peak_requests_in_30_minutes"], 2)
        self.assertEqual(self.result(60)["peak_requests_in_60_minutes"], 4)

    def test_output_contains_no_content_paths_or_identifiers(self):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(summary.main([str(self.root)]), 0)
        text = buffer.getvalue()
        json.loads(text)
        for forbidden in (SECRET, SECRET_PATH, "notes.txt", str(self.root), "r1", "m1", "t1", "agent-a", "wf_abc"):
            self.assertNotIn(forbidden, text)

    def test_unsafe_labels_are_replaced(self):
        self.assertEqual(summary.safe_label("claude-sonnet-5-5"), "claude-sonnet-5-5")
        self.assertEqual(summary.safe_label("bad label/with path"), "other")
        self.assertEqual(summary.safe_label(None, "unknown"), "unknown")

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = summary.main([*args])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_non_positive_window_is_rejected_without_traceback(self):
        for value in ("0", "-5", "abc", "1.5"):
            code, out, err = self.run_cli("--window-minutes", value, str(self.root))
            self.assertEqual(code, 2, value)
            self.assertEqual(out, "")
            self.assertIn("positive integer", err)
            self.assertNotIn("Traceback", err)
        with self.assertRaises(ValueError):
            summary.summarize([self.root], 0)

    def test_mixed_naive_and_aware_timestamps(self):
        rows = [assistant("n1", "n1", "claude-sonnet-5-5", 0, (1, 1, 1, 1))]
        rows[0]["timestamp"] = "2026-01-02T10:00:00"  # naive, read as UTC
        rows.append(assistant("n2", "n2", "claude-sonnet-5-5", 0, (1, 1, 1, 1)))
        rows[1]["timestamp"] = "2026-01-02T11:10:00+01:00"  # 10:10 UTC
        rows.append(assistant("n3", "n3", "claude-sonnet-5-5", 0, (1, 1, 1, 1)))
        rows[2]["timestamp"] = "not a time"
        self.write("mixed/session.jsonl", rows)
        result = summary.summarize([self.root / "mixed"], 15)
        self.assertEqual(result["scope"]["unique_requests"], 3)
        self.assertEqual(result["peak_requests_in_15_minutes"], 2)
        self.assertEqual(result["scope"]["first"], "2026-01-02T10:00:00+00:00")

    def test_unexpected_field_types_are_tolerated_and_not_echoed(self):
        self.write("odd/session.jsonl", [
            {"type": "assistant", "message": [SECRET]},
            {"type": "assistant", "message": {"id": [SECRET], "model": {"x": SECRET}, "content": SECRET,
                                              "usage": {"input_tokens": SECRET, "output_tokens": -4,
                                                        "cache_read_input_tokens": True, "cache_creation_input_tokens": 1e400}},
             "requestId": {"a": SECRET}, "timestamp": 12345, "isApiErrorMessage": "yes"},
            {"type": "assistant", "requestId": "e", "isApiErrorMessage": True, "quotaLimits": [SECRET],
             "error": SECRET, "message": {"id": "e", "usage": {}}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": [SECRET],
                                                      "content": {"nested": SECRET}, "is_error": SECRET}]}},
            [SECRET], "plain string", 42,
        ])
        (self.root / "odd/agent.meta.json").write_text(json.dumps([SECRET]), encoding="utf-8")
        code, out, err = self.run_cli(str(self.root / "odd"))
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["scope"]["unique_requests"], 1)
        self.assertEqual(result["totals"]["output_tokens"], 0)
        self.assertEqual(result["totals"]["cache_read_input_tokens"], 0)
        self.assertEqual(result["tools"]["unmatched"]["errors"], 0)
        self.assertEqual(result["api_error_labels"], {"top_level:other": 1})
        self.assertEqual(result["scope"]["malformed_lines"], 3)
        self.assertNotIn(SECRET, out + err)

    def test_unreadable_log_is_counted_not_echoed(self):
        (self.root / "locked" / f"{SECRET}.jsonl").mkdir(parents=True)  # a directory cannot be opened as a file
        code, out, err = self.run_cli(str(self.root / "locked"))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["scope"]["unreadable_files"], 1)
        self.assertNotIn(SECRET, out + err)

    def test_unexpected_failure_reports_kind_only(self):
        original = summary.summarize
        def explode(*_args, **_kwargs):
            raise RuntimeError(f"{SECRET} {SECRET_PATH}")
        summary.summarize = explode
        self.addCleanup(setattr, summary, "summarize", original)
        code, out, err = self.run_cli(str(self.root))
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("RuntimeError", err)
        self.assertNotIn(SECRET, err)
        self.assertNotIn(SECRET_PATH, err)
        self.assertNotIn("Traceback", err)

    def test_logs_are_not_modified(self):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.result()
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})


if __name__ == "__main__":
    unittest.main()
