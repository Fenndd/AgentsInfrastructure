#!/usr/bin/env python3
"""Optional, read-only checks for the infrastructure source (Python stdlib only).

This checks repository structure and documented static preferences, not whether a
client loaded instructions or supports a model. Run with Python 3.11 or newer.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import tomllib
from urllib.parse import unquote, urlsplit

# Explicit invariants protect the approved combinations if policy and presets
# drift together. Preset values themselves are compared with the policy table.
CODEX_ROWS = [
    ("1", "gpt-6-luna", "max"),
    ("2", "gpt-6.1-sol", "medium"),
    ("3", "gpt-6.1-sol", "high"),
    ("4", "gpt-6-astra", "high"),
]
CLAUDE_ROWS = [
    ("1", "haiku-high", "Haiku 5.5", "high"),
    ("2", "sonnet-high", "Sonnet 5.5", "high"),
    ("2", "sonnet-high-lean", "Sonnet 5.5", "high"),
    ("3", "opus-medium", "Opus 5.5", "medium"),
    ("3", "opus-high", "Opus 5.5", "high"),
    ("4", "opus-max", "Opus 5.5", "max"),
]
# Predeclared role presets: (name, tier, model, effort, tools). Read-only roles
# must not list a writing tool; their policy table is compared with these rows.
ROLE_ROWS = [
    ("reviewer", "2", "Sonnet 5.5", "high", ("Read", "Grep", "Glob", "Bash")),
    ("verifier", "2", "Sonnet 5.5", "medium", ("Read", "Grep", "Glob", "Bash")),
    ("scout", "1", "Haiku 5.5", "high", ("Read", "Grep", "Glob")),
    ("Explore", "1", "Haiku 5.5", "high", ("Read", "Grep", "Glob")),
]
LEAN_TOOLS = ("Read", "Edit", "Write", "Bash", "Grep", "Glob")
# Codex custom agents in .codex/agents/: (name, tier, model, effort, read-only).
# Codex has no per-agent tool list; a read-only role says "read-only" in its
# description (the usage guard relies on that) and lean/role agents switch
# off apps, plugins and memories.
CODEX_AGENT_ROWS = [
    ("luna_max", "1", "gpt-6-luna", "max", False),
    ("sol_medium", "2", "gpt-6.1-sol", "medium", False),
    ("sol_medium_lean", "2", "gpt-6.1-sol", "medium", False),
    ("sol_high", "3", "gpt-6.1-sol", "high", False),
    ("astra_high", "4", "gpt-6-astra", "high", False),
    ("reviewer", "2", "gpt-6.1-sol", "medium", True),
    ("verifier", "2", "gpt-6.1-sol", "medium", True),
    ("scout", "1", "gpt-6-luna", "max", True),
    ("explorer", "1", "gpt-6-luna", "max", True),
]
CODEX_LEAN_FEATURES = {"apps": False, "plugins": False, "memories": False}
WRITING_TOOLS = {"Edit", "Write", "NotebookEdit"}
# Always-loaded or executor-loaded files stay small; rarely used rules live in
# on-demand documents and skills. Byte budgets guard against regrowth.
CONTEXT_BUDGETS = {
    "templates/AGENTS.md": 8000,
    "docs/engineering/SUBAGENT_DUTIES.md": 4000,
    ".claude/agents/*.md": 1300,
    ".codex/agents/*.toml": 1800,
}
REQUIRED_SOURCES = {
    "templates/AGENTS.md", "CLAUDE.md", "GEMINI.md", ".agents/skills/",
    ".claude/skills/", ".claude/agents/", ".claude/hooks/", ".claude/settings.json", ".codex/agents/", ".codex/hooks.json", ".editorconfig", ".gitattributes",
    ".gitignore", "docs/engineering/AI_ORCHESTRATION.md", "docs/engineering/USAGE_GUARD.md",
    "docs/engineering/DEVELOPMENT_WORKFLOW.md", "docs/engineering/TASK_FORMAT.md",
    "docs/engineering/SUBAGENT_DUTIES.md",
    "presets/codex-config.toml",
}


def unfenced(text: str) -> str:
    """Blank fenced examples, retaining line numbers for diagnostics."""
    result = []
    fence = None
    for line in text.splitlines():
        match = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if fence:
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence):
                fence = None
            result.append("")
        elif match:
            fence = match[1]
            result.append("")
        else:
            result.append(line)
    return "\n".join(result)


def inline_links(text: str):
    """Yield real inline Markdown destinations, not code-span illustrations."""
    for number, line in enumerate(unfenced(text).splitlines(), 1):
        # Preserve links with code-formatted labels; remove standalone code spans.
        line = re.sub(r"(`+)(.*?)\1", lambda m: "" if "](" in m[2] else m[0], line)
        for match in re.finditer(r"!?\[[^\]\n]*\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+['\"][^\n]*?['\"])?\s*\)", line):
            yield number, match[1].strip("<>")


def local_target(document: Path, destination: str) -> Path | None:
    parsed = urlsplit(destination)
    if parsed.scheme or parsed.netloc or not parsed.path:
        return None
    return (document.parent / unquote(parsed.path)).resolve()


def check_links(root: Path) -> list[str]:
    errors = []
    for document in sorted(root.rglob("*.md")):
        relative = document.relative_to(root)
        if any(part in {".git", "node_modules", "__pycache__", ".venv", ".agent-local"} for part in relative.parts)                 or relative.parts[0] == "temp":  # ignored local working folders are not part of the source
            continue
        for line, destination in inline_links(document.read_text(encoding="utf-8-sig")):
            target = local_target(document, destination)
            if target is not None and not target.exists():
                errors.append(f"{relative}:{line}: broken local link: {destination}")
    return errors


def frontmatter(path: Path) -> dict[str, str]:
    """Read the simple scalar frontmatter used by this source, without YAML deps."""
    text = path.read_text(encoding="utf-8-sig")
    match = re.match(r"\A---\s*\n(.*?)\n---(?:\s*\n|$)", text, re.S)
    if not match:
        raise ValueError("missing frontmatter")
    values = {}
    for line in match[1].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition(":")
        if not separator:
            raise ValueError("unsupported frontmatter line")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def check_skills(root: Path) -> list[str]:
    errors = []
    canonical = {p.parent.name: p for p in (root / ".agents/skills").glob("*/SKILL.md")}
    adapters = {p.parent.name: p for p in (root / ".claude/skills").glob("*/SKILL.md")}
    for name in sorted(canonical.keys() | adapters.keys()):
        if name not in canonical or name not in adapters:
            errors.append(f"skill {name}: missing canonical skill or Claude adapter")
            continue
        try:
            source, adapter = frontmatter(canonical[name]), frontmatter(adapters[name])
            if source.get("name") != name:
                errors.append(f"skill {name}: canonical frontmatter name does not match directory")
            for field in ("name", "description"):
                if not source.get(field) or source.get(field) != adapter.get(field):
                    errors.append(f"skill {name}: adapter {field} differs from canonical frontmatter")
            targets = {local_target(adapters[name], target) for _, target in inline_links(adapters[name].read_text(encoding="utf-8-sig"))}
            if canonical[name].resolve() not in targets:
                errors.append(f"skill {name}: adapter lacks a link to its canonical SKILL.md")
        except ValueError as exc:
            errors.append(f"skill {name}: {exc}")
    if not canonical:
        errors.append("no canonical skills found")
    return errors


def table_rows(text: str, header: str) -> list[list[str]]:
    """Read one table by its exact header, without depending on section prose."""
    lines = unfenced(text).splitlines()
    for index, line in enumerate(lines):
        if line.strip() != header:
            continue
        rows = []
        for row in lines[index + 2:]:
            if not row.strip().startswith("|"):
                break
            rows.append([cell.strip().strip("`") for cell in row.strip().strip("|").split("|")])
        return rows
    return []


def check_payload(root: Path) -> list[str]:
    readme = root / "README.md"
    if not readme.is_file():
        return ["README.md: missing source inventory"]
    rows = table_rows(readme.read_text(encoding="utf-8-sig"), "| Source | Destination | Purpose |")
    sources = {row[0] for row in rows if len(row) == 3}
    errors = [f"README.md: missing required payload source: {p}" for p in sorted(REQUIRED_SOURCES - sources)]
    for source in sorted(sources):
        if not (root / source).exists():
            errors.append(f"README.md: payload source does not exist: {source}")
    return errors


def check_routing(root: Path) -> list[str]:
    policy = root / "docs/engineering/AI_ORCHESTRATION.md"
    if not policy.is_file():
        return ["missing docs/engineering/AI_ORCHESTRATION.md"]
    text = policy.read_text(encoding="utf-8-sig")
    errors = []
    codex = []
    for row in table_rows(text, "| Tier | Model | Effort |"):
        if len(row) == 3:
            model = re.search(r"`([^`]+)`", row[1])
            codex.append((row[0], model[1] if model else row[1], row[2].split()[0]))
    if codex != CODEX_ROWS:
        errors.append("Codex policy table differs from approved tier/model/effort combinations")
    claude = [tuple(row[:4]) for row in table_rows(text, "| Tier | Preset | Model | Effort | Selection within tier |") if len(row) == 5]
    if claude != CLAUDE_ROWS:
        errors.append("Claude policy table differs from approved tier/preset/model/effort combinations")
    roles = [(row[0], row[1], row[2], row[3], tuple(c.strip() for c in row[4].split(","))) for row in
             table_rows(text, "| Preset | Tier | Model | Effort | Tools | Use |") if len(row) == 6]
    if roles != ROLE_ROWS:
        errors.append("Claude role-preset table differs from approved role/tier/model/effort/tools combinations")
    directory = root / ".claude/agents"
    expected_names = {row[1] for row in CLAUDE_ROWS} | {row[0] for row in ROLE_ROWS}
    actual_names = {p.stem for p in directory.glob("*.md")}
    if actual_names != expected_names:
        errors.append("Claude preset inventory must be exactly: " + ", ".join(sorted(expected_names)))
    presets = [(name, model, effort, LEAN_TOOLS if name == "sonnet-high-lean" else None) for _, name, model, effort in claude]
    presets += [(name, model, effort, tools) for name, _, model, effort, tools in ROLE_ROWS]
    for name, model, effort, tools in presets:
        path = directory / f"{name}.md"
        if not path.is_file():
            errors.append(f"Claude preset missing: {name}")
            continue
        try:
            values = frontmatter(path)
            fixed_model = "claude-" + model.lower().replace(" ", "-").replace(".", "-")
            if any(values.get(key) != value for key, value in (("name", name), ("model", fixed_model), ("effort", effort))):
                errors.append(f"Claude preset {name}: name/model/effort differs from policy")
            if tools is not None:
                actual = tuple(c.strip() for c in values.get("tools", "").split(",") if c.strip())
                if actual != tools:
                    errors.append(f"Claude preset {name}: tools allowlist differs from policy")
                if name in {row[0] for row in ROLE_ROWS} and (WRITING_TOOLS & set(actual)):
                    errors.append(f"Claude preset {name}: read-only role lists a writing tool")
        except ValueError as exc:
            errors.append(f"Claude preset {name}: {exc}")
    errors += check_codex_agents(root, text)
    config = root / "presets/codex-config.toml"
    if config.exists():
        try:
            values = tomllib.loads(config.read_text(encoding="utf-8-sig"))
            # This exact source fragment sets the compaction limit and executor
            # defaults only. Do not apply this restriction to a destination's
            # general client config.
            expected = {"model_auto_compact_token_limit": 300000, "agents": {
                "default_subagent_model": "gpt-6.1-sol",
                "default_subagent_reasoning_effort": "medium",
            }, "features": {"sleep_tool": False, "multi_agent_v2": {
                "min_wait_timeout_ms": 300000,
                "default_wait_timeout_ms": 1800000,
            }}}
            if values != expected:
                errors.append("presets/codex-config.toml: expected only the 300k compaction limit, blocking agent waits and [agents] fixed gpt-6.1-sol / medium executor defaults")
        except tomllib.TOMLDecodeError as exc:
            errors.append(f"presets/codex-config.toml: invalid TOML: {exc}")
    return sorted(set(errors))


def check_codex_agents(root: Path, policy: str) -> list[str]:
    """`.codex/agents/*.toml` must match the policy's Codex agent table and CODEX_AGENT_ROWS."""
    errors = []
    rows = [tuple(c.strip("`") for c in row[:4]) for row in table_rows(policy, "| Agent | Tier | Model | Effort | Use |") if len(row) == 5]
    if rows != [row[:4] for row in CODEX_AGENT_ROWS]:
        errors.append("Codex agent table differs from approved agent/tier/model/effort combinations")
    directory = root / ".codex/agents"
    if not directory.is_dir():
        return errors
    agents = {}
    for path in sorted(directory.glob("*.toml")):
        try:
            values = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except tomllib.TOMLDecodeError as exc:
            errors.append(f"{path.relative_to(root).as_posix()}: invalid TOML: {exc}")
            continue
        if values.get("name") != path.stem:
            errors.append(f"{path.relative_to(root).as_posix()}: name must equal the file name")
        if any(not values.get(k) for k in ("name", "description", "developer_instructions")):
            errors.append(f"{path.relative_to(root).as_posix()}: name, description and developer_instructions are required")
        if "SUBAGENT_DUTIES.md" not in values.get("developer_instructions", ""):
            errors.append(f"{path.relative_to(root).as_posix()}: executor profile must point to SUBAGENT_DUTIES.md")
        agents[path.stem] = values
    if set(agents) != {row[0] for row in CODEX_AGENT_ROWS}:
        errors.append("Codex agent inventory must be exactly: " + ", ".join(sorted(r[0] for r in CODEX_AGENT_ROWS)))
    for name, _, model, effort, read_only in CODEX_AGENT_ROWS:
        values = agents.get(name)
        if values is None:
            continue
        if (values.get("model"), values.get("model_reasoning_effort")) != (model, effort):
            errors.append(f"Codex agent {name}: model/effort differs from policy")
        if ("read-only" in values.get("description", "").lower()) != read_only:
            errors.append(f"Codex agent {name}: description must {'' if read_only else 'not '}say read-only")
        if (read_only or name.endswith("_lean")) and values.get("features") != CODEX_LEAN_FEATURES:
            errors.append(f"Codex agent {name}: expected [features] apps, plugins and memories false")
    return errors


def check_context(root: Path) -> list[str]:
    errors = []
    for pattern, limit in CONTEXT_BUDGETS.items():
        for path in sorted(root.glob(pattern)):
            size = len(path.read_bytes())
            if size > limit:
                errors.append(f"{path.relative_to(root).as_posix()}: {size} bytes exceeds always-loaded budget {limit}")
    for path in sorted((root / ".claude/agents").glob("*.md")):
        text = path.read_text(encoding="utf-8-sig")
        if "SUBAGENT_DUTIES.md" not in text or "common sections" in text:
            errors.append(f"{path.relative_to(root).as_posix()}: executor profile must point to SUBAGENT_DUTIES.md, not the full policy")
    ignore = root / ".gitignore"
    if ignore.exists() and ".agent-local/" not in ignore.read_text(encoding="utf-8-sig").splitlines():
        errors.append(".gitignore: missing .agent-local/ for local logs and checkpoints")
    return errors


USAGE_GUARD_EVENTS = ("SessionStart", "UserPromptSubmit", "SubagentStart", "SubagentStop", "PostToolUse")


def check_hooks(root: Path) -> list[str]:
    """The project's hook settings must be valid JSON, point at existing hook files and register the usage guard."""
    path = root / ".claude/settings.json"
    if not path.is_file():
        return []
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
        hooks = settings.get("hooks", {})
    except (json.JSONDecodeError, AttributeError) as exc:
        return [f".claude/settings.json: invalid JSON or shape: {exc}"]
    errors = []
    # Source only (a destination has no presets/): the template sets 300k main-session compaction.
    if (root / "presets/codex-config.toml").is_file() and settings.get("autoCompactWindow") != 300000:
        errors.append('.claude/settings.json: expected "autoCompactWindow": 300000')
    registered = set()
    for event, groups in (hooks.items() if isinstance(hooks, dict) else []):
        for group in groups if isinstance(groups, list) else []:
            for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                command = hook.get("command", "") if isinstance(hook, dict) else ""
                for match in re.finditer(r"\.claude/hooks/([\w.-]+)", command):
                    if not (root / ".claude/hooks" / match[1]).is_file():
                        errors.append(f".claude/settings.json: {event} hook file missing: .claude/hooks/{match[1]}")
                    elif match[1] == "usage_guard.py":
                        registered.add(event)
    if (root / ".claude/hooks/usage_guard.py").is_file():
        errors += [f".claude/settings.json: usage_guard.py is not registered for {e}" for e in USAGE_GUARD_EVENTS if e not in registered]
    return errors


def check_codex_hooks(root: Path) -> list[str]:
    """`.codex/hooks.json` must register the canonical usage guard in Codex mode for every guard event."""
    path = root / ".codex/hooks.json"
    if not path.is_file() or not (root / ".claude/hooks/usage_guard.py").is_file():
        return []
    try:
        hooks = json.loads(path.read_text(encoding="utf-8-sig")).get("hooks", {})
    except (json.JSONDecodeError, AttributeError) as exc:
        return [f".codex/hooks.json: invalid JSON or shape: {exc}"]
    registered = set()
    for event, groups in (hooks.items() if isinstance(hooks, dict) else []):
        for group in groups if isinstance(groups, list) else []:
            for hook in group.get("hooks", []) if isinstance(group, dict) else []:
                if not isinstance(hook, dict):
                    continue
                commands = [hook.get("command", ""), hook.get("commandWindows", "")]
                if all(".claude/hooks/usage_guard.py" in c and "--client codex" in c for c in commands):
                    registered.add(event)
    return [f".codex/hooks.json: usage_guard.py --client codex (command and commandWindows) is not registered for {e}"
            for e in USAGE_GUARD_EVENTS if e not in registered]


def check_skill_scripts(root: Path) -> list[str]:
    """Skill-referenced scripts must exist inside the skill so a copy of .agents/skills/ is complete."""
    errors = []
    for skill in sorted((root / ".agents/skills").glob("*/SKILL.md")):
        for match in re.finditer(r"\.agents/skills/([\w-]+)/(scripts/[\w./-]+\.py)", skill.read_text(encoding="utf-8-sig")):
            if not (root / ".agents/skills" / match[1] / match[2]).is_file():
                errors.append(f"{skill.relative_to(root).as_posix()}: referenced script missing: {match[0]}")
    return errors


def validate(root: Path) -> list[str]:
    errors = []
    for check in (check_payload, check_skills, check_routing, check_links, check_context, check_skill_scripts, check_hooks,
                  check_codex_hooks):
        errors.extend(check(root))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        parser.error(f"root is not a directory: {root}")
    try:
        errors = validate(root)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Validation failed: {exc}", file=sys.stderr)
        return 1
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        print(f"Infrastructure validation failed: {len(errors)} issue(s).", file=sys.stderr)
        return 1
    print("Infrastructure validation passed (static source checks only).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
