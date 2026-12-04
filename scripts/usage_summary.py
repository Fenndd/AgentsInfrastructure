#!/usr/bin/env python3
"""Content-free usage aggregates from local Claude Code session logs (stdlib only).

Reads `*.jsonl` session logs under the given paths, read-only, and prints numeric
aggregates: deduplicated requests, token counters by model and log source, context
size distribution, request bursts, tool calls and serialized result sizes, repeated
identical reads, subagent preset metadata, refused responses with their status labels,
and the distinct limit windows (limit type and reset time) those refusals fell in.
Refusals are events: concurrent agents can produce many in one window.

It never prints prompts, tool inputs or results, file paths, or identifiers; only
counts, sizes, model/tool/agent-type labels, and short enumerated status labels.
Unreadable logs and unexpected field types are counted or ignored; on an
unexpected failure it reports only the exception type, never a traceback.
Timestamps without an offset are treated as UTC.
Raw token counters do not translate into a share of a subscription limit; use the
client's own usage display for that. Run with Python 3.11 or newer.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys

TOKEN_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
LABEL = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
STATUS = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def safe_label(value: object, fallback: str = "other") -> str:
    """Keep only short enumerated labels (model, tool, preset, status names)."""
    return value if isinstance(value, str) and LABEL.match(value) else fallback


def status_label(value: object) -> str:
    """Error and limit fields are enumerations such as rate_limit or five_hour."""
    return value if isinstance(value, str) and STATUS.match(value) else "other"


def source_kind(path: Path) -> str:
    parts = {p.lower() for p in path.parts}
    if "workflows" in parts:
        return "workflow_agent"
    if "subagents" in parts:
        return "subagent"
    return "top_level"


def as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list:
    return value if isinstance(value, list) else []


def as_count(value: object) -> int:
    """Token counters are non-negative integers; anything else counts as zero."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value < 0:
        return 0
    return int(value) if value != float("inf") else 0


def as_key(value: object) -> str | int | None:
    return value if isinstance(value, (str, int)) and not isinstance(value, bool) else None


def parse_time(value: object) -> datetime | None:
    """Parse ISO timestamps; a naive timestamp is taken as UTC so all compare."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


UNREADABLE = object()  # marker yielded when a log cannot be read; no path or content


def records(path: Path):
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except (ValueError, RecursionError):
                    yield None
                    continue
                yield record if isinstance(record, dict) else None
    except OSError:
        yield UNREADABLE


def serialized_size(content: object) -> int:
    if isinstance(content, str):
        return len(content.encode("utf-8"))
    return len(json.dumps(content, ensure_ascii=False).encode("utf-8"))


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * (len(ordered) - 1) + 0.5))]


def peak_window(times: list[datetime], minutes: int) -> int:
    ordered, best, start = sorted(times), 0, 0
    span = timedelta(minutes=minutes)
    for end, moment in enumerate(ordered):
        while moment - ordered[start] >= span:
            start += 1
        best = max(best, end - start + 1)
    return best


def summarize(paths: list[Path], window_minutes: int = 30) -> dict:
    if isinstance(window_minutes, bool) or not isinstance(window_minutes, int) or window_minutes < 1:
        raise ValueError("window_minutes must be a positive integer")
    files = sorted({f for p in paths for f in ([p] if p.is_file() else p.rglob("*.jsonl")) if f.name != "journal.jsonl"})
    requests: dict[tuple, dict] = {}
    entries = malformed = 0
    tool_calls: Counter = Counter()
    tool_bytes: Counter = Counter()
    tool_errors: Counter = Counter()
    tool_names: dict[str, str] = {}
    read_keys: Counter = Counter()
    limit_status: Counter = Counter()
    limit_windows: set = set()
    api_errors: Counter = Counter()
    error_keys: set = set()
    sessions_by_source: dict[str, set] = defaultdict(set)
    unreadable = 0
    for file in files:
        kind = source_kind(file)
        sessions_by_source[kind].add(file)
        for record in records(file):
            if record is UNREADABLE:
                unreadable += 1
                continue
            if record is None:
                malformed += 1
                continue
            message = as_dict(record.get("message"))
            if record.get("type") == "assistant":
                usage = message.get("usage")
                if not isinstance(usage, dict):
                    continue
                entries += 1
                key = (as_key(record.get("requestId")), as_key(message.get("id")))
                if key == (None, None):
                    key = ("entry", str(file), entries)
                if record.get("isApiErrorMessage") is True:
                    if key not in error_keys:
                        error_keys.add(key)
                        api_errors[f"{kind}:{status_label(record.get('error'))}"] += 1
                        limits = as_dict(record.get("quotaLimits"))
                        if limits:
                            reset = limits.get("resetsAt")
                            if isinstance(reset, (int, float)) and not isinstance(reset, bool):
                                limit_windows.add((status_label(limits.get("rateLimitType")), reset))
                            limit_status[f"{status_label(limits.get('rateLimitType'))}:{status_label(limits.get('status'))}"] += 1
                    continue
                tokens = {f: as_count(usage.get(f)) for f in TOKEN_FIELDS}
                previous = requests.get(key)
                if previous is None or tokens["output_tokens"] >= previous["tokens"]["output_tokens"]:
                    requests[key] = {
                        "model": safe_label(message.get("model"), "unknown"),
                        "source": kind if previous is None else previous["source"],
                        "time": parse_time(record.get("timestamp")),
                        "tokens": tokens,
                        "file": file,
                    }
                for block in as_list(message.get("content")):
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        name = safe_label(block.get("name"), "mcp_or_other")
                        tool_id = block.get("id")
                        if isinstance(tool_id, str) and tool_id not in tool_names:
                            tool_names[tool_id] = name
                            tool_calls[name] += 1
                            if name == "Read":
                                read_keys[(file, digest(block.get("input")))] += 1
            elif record.get("type") == "user":
                for block in as_list(message.get("content")):
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        tool_id = block.get("tool_use_id")
                        name = tool_names.get(tool_id, "unmatched") if isinstance(tool_id, str) else "unmatched"
                        tool_bytes[name] += serialized_size(block.get("content"))
                        tool_errors[name] += block.get("is_error") is True

    agent_types: Counter = Counter()
    for path in paths:
        for meta in ([path] if path.is_file() else path.rglob("*.meta.json")):
            if not meta.name.endswith(".meta.json"):
                continue
            try:
                data = as_dict(json.loads(meta.read_text(encoding="utf-8", errors="replace")))
            except (OSError, ValueError, RecursionError):
                unreadable += 1
                continue
            agent_types[f"{safe_label(data.get('agentType'))}|{safe_label(data.get('model'), 'default')}"] += 1

    def bucket(items) -> dict:
        totals = {f: 0 for f in TOKEN_FIELDS}
        count = 0
        for item in items:
            count += 1
            for field in TOKEN_FIELDS:
                totals[field] += item["tokens"][field]
        prompt = totals["input_tokens"] + totals["cache_creation_input_tokens"] + totals["cache_read_input_tokens"]
        totals["requests"] = count
        totals["cache_read_share_of_prompt"] = round(totals["cache_read_input_tokens"] / prompt, 4) if prompt else 0.0
        return totals

    values = list(requests.values())
    by_model = defaultdict(list)
    by_source = defaultdict(list)
    by_source_model: Counter = Counter()
    per_file = Counter()
    per_workflow: dict[str, list] = defaultdict(lambda: [set(), 0])
    for item in values:
        by_model[item["model"]].append(item)
        by_source[item["source"]].append(item)
        by_source_model[f"{item['source']}|{item['model']}"] += 1
        per_file[item["file"]] += 1
        workflow = next((part for part in item["file"].parts if part.startswith("wf_")), None)
        if item["source"] == "workflow_agent" and workflow:
            per_workflow[workflow][0].add(item["file"])
            per_workflow[workflow][1] += 1
    fan_out = sorted(((len(files), count) for files, count in per_workflow.values()), reverse=True)
    context = [sum(item["tokens"][f] for f in TOKEN_FIELDS[:3]) for item in values]
    times = [item["time"] for item in values if item["time"] is not None]
    repeated_reads = sum(n - 1 for n in read_keys.values() if n > 1)
    largest_files = sorted(per_file.values(), reverse=True)
    return {
        "scope": {
            "log_files": len(files),
            "log_files_by_source": {k: len(v) for k, v in sorted(sessions_by_source.items())},
            "assistant_usage_entries": entries,
            "unique_requests": len(values),
            "duplicate_entries": entries - len(values) - len(error_keys),
            "api_error_responses": len(error_keys),
            "malformed_lines": malformed,
            "unreadable_files": unreadable,
            "first": min(times).isoformat() if times else None,
            "last": max(times).isoformat() if times else None,
        },
        "totals": bucket(values),
        "by_model": {k: bucket(v) for k, v in sorted(by_model.items())},
        "by_source": {k: bucket(v) for k, v in sorted(by_source.items())},
        "requests_by_source_and_model": dict(sorted(by_source_model.items())),
        "workflow_fan_out": {
            "workflows": len(fan_out),
            "agents_per_workflow": [agents for agents, _ in fan_out],
            "requests_per_workflow": [count for _, count in fan_out],
        },
        "context_tokens_per_request": {
            "median": int(statistics.median(context)) if context else 0,
            "p90": percentile(context, 0.9),
            "max": max(context, default=0),
            "over_100k": sum(c > 100_000 for c in context),
            "over_200k": sum(c > 200_000 for c in context),
        },
        "requests_per_log_file": {
            "median": int(statistics.median(largest_files)) if largest_files else 0,
            "top5": largest_files[:5],
        },
        f"peak_requests_in_{window_minutes}_minutes": peak_window(times, window_minutes),
        "tools": {
            name: {"calls": tool_calls[name], "result_bytes": tool_bytes[name], "errors": tool_errors[name]}
            for name in sorted(tool_calls | tool_bytes, key=lambda n: -tool_bytes[n])
        },
        "repeated_identical_reads": repeated_reads,
        "subagent_presets": dict(sorted(agent_types.items())),
        "api_error_labels": dict(sorted(api_errors.items())),
        "rate_limit_status_labels": dict(sorted(limit_status.items())),
        # Refused responses are events; distinct (limit type, reset time) pairs approximate limit windows hit.
        "rate_limit_windows_hit": dict(sorted(Counter(kind for kind, _ in limit_windows).items())),
    }


def positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a positive integer") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", type=Path, help="log directory or .jsonl file (read-only)")
    parser.add_argument("--window-minutes", type=positive_int, default=30, help="burst window, a positive integer")
    args = parser.parse_args(argv)
    if any(not p.exists() for p in args.paths):
        parser.error("a given path does not exist")
    try:
        result = summarize(args.paths, args.window_minutes)
    except Exception as exc:  # report the kind only: never paths or log content
        print(f"usage_summary: failed ({type(exc).__name__}); no partial output written", file=sys.stderr)
        return 1
    json.dump(result, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
