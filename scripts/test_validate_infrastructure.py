"""Regression tests for the optional source checker; no product test suite."""
from pathlib import Path
import json
import tempfile
import unittest

import validate_infrastructure as checker


POLICY = """# Synthetic routing fixture
| Tier | Model | Effort |
| --- | --- | --- |
| 1 | GPT-6 Luna (`gpt-6-luna`) | max (always) |
| 2 | GPT-6.1 Sol (`gpt-6.1-sol`) | medium |
| 3 | GPT-6.1 Sol (`gpt-6.1-sol`) | high |
| 4 | GPT-6 Astra (`gpt-6-astra`) | high |

| Tier | Preset | Model | Effort | Selection within tier |
| --- | --- | --- | --- | --- |
| 1 | `haiku-high` | Haiku 5.5 | high | Collection. |
| 2 | `sonnet-high` | Sonnet 5.5 | high | Default. |
| 2 | `sonnet-high-lean` | Sonnet 5.5 | high | Lean code worker. |
| 3 | `opus-medium` | Opus 5.5 | medium | Focused. |
| 3 | `opus-high` | Opus 5.5 | high | Focused with limited checks. |
| 4 | `opus-max` | Opus 5.5 | max | Exceptional. |

| Preset | Tier | Model | Effort | Tools | Use |
| --- | --- | --- | --- | --- | --- |
| `reviewer` | 2 | Sonnet 5.5 | high | Read, Grep, Glob, Bash | Review. |
| `verifier` | 2 | Sonnet 5.5 | medium | Read, Grep, Glob, Bash | Verify. |
| `scout` | 1 | Haiku 5.5 | high | Read, Grep, Glob | Search. |
| `Explore` | 1 | Haiku 5.5 | high | Read, Grep, Glob | Override. |

| Agent | Tier | Model | Effort | Use |
| --- | --- | --- | --- | --- |
| `luna_max` | 1 | `gpt-6-luna` | max | Collection. |
| `luna_max_lean` | 1 | `gpt-6-luna` | max | Lean collection. |
| `sol_medium` | 2 | `gpt-6.1-sol` | medium | Default. |
| `sol_medium_lean` | 2 | `gpt-6.1-sol` | medium | Lean. |
| `sol_high` | 3 | `gpt-6.1-sol` | high | Focused. |
| `astra_high` | 4 | `gpt-6-astra` | high | Exceptional. |
| `reviewer` | 2 | `gpt-6.1-sol` | medium | Review. |
| `verifier` | 2 | `gpt-6.1-sol` | medium | Verify. |
| `scout` | 1 | `gpt-6-luna` | max | Search. |
| `explorer` | 1 | `gpt-6-luna` | max | Override. |

| Tier | Gemini Model | Effort |
| --- | --- | --- |
| 1 | Gemini 4 Hydrogen (`gemini-4-hydrogen`) | medium |
| 2 | Gemini 4 Neon (`gemini-4-neon`) | medium |
| 3 | Gemini 4 Neon (`gemini-4-neon`) | high |
| 4 | Gemini 4 Carbon (`gemini-4-carbon`) | high |

| Gemini CLI Agent | Tier | Model | Effort | Tools | Use |
| --- | --- | --- | --- | --- | --- |
| `hydrogen-medium` | 1 | `gemini-4-hydrogen` | medium | Inherited | Default. |
| `hydrogen-medium-lean` | 1 | `gemini-4-hydrogen` | medium | `read_file, write_file, replace, grep_search, glob, run_shell_command` | Lean. |
| `neon-medium` | 2 | `gemini-4-neon` | medium | Inherited | Exception. |
| `neon-medium-lean` | 2 | `gemini-4-neon` | medium | `read_file, write_file, replace, grep_search, glob, run_shell_command` | Lean exception. |
| `neon-high` | 3 | `gemini-4-neon` | high | Inherited | Focused. |
| `carbon-high` | 4 | `gemini-4-carbon` | high | Inherited | Gate. |
| `reviewer` | 2 | `gemini-4-neon` | medium | `read_file, grep_search, glob, run_shell_command` | Review. |
| `verifier` | 2 | `gemini-4-neon` | medium | `read_file, grep_search, glob, run_shell_command` | Verify. |
| `scout` | 1 | `gemini-4-hydrogen` | medium | `read_file, grep_search, glob` | Search. |
| `codebase_investigator` | 1 | `gemini-4-hydrogen` | medium | `read_file, grep_search, glob` | Override. |

| Antigravity Agent | Tier | Model | Tools | Use |
| --- | --- | --- | --- | --- |
| `hydrogen-medium` | 1 | `flash` | Inherited | Default. |
| `hydrogen-medium-lean` | 1 | `flash` | `read_file, write_file, edit_file, run_command` | Lean. |
| `neon-medium` | 2 | `inherit` | Inherited | Exception. |
| `neon-medium-lean` | 2 | `inherit` | `read_file, write_file, edit_file, run_command` | Lean exception. |
| `neon-high` | 3 | `pro` | Inherited | Focused. |
| `carbon-high` | 4 | `pro` | Inherited | Gate. |
| `reviewer` | 2 | `inherit` | `read_file, run_command` | Review. |
| `verifier` | 2 | `inherit` | `read_file, run_command` | Verify. |
| `scout` | 1 | `flash` | `read_file` | Search. |
"""

PROFILE_FEATURES = {
    **{name: {"apps": False, "plugins": False, "memories": False}
       for name in ("luna_max_lean", "sol_medium_lean", "reviewer", "verifier", "scout", "explorer")},
}


def feature_block(features):
    fields = "\n".join(f"{key} = {str(value).lower()}" for key, value in features.items())
    return f"\n[features]\n{fields}\n"


def codex_agent(name, model, effort, read_only=False, features=None):
    desc = "Tier read-only role." if read_only else "Tier role."
    feats = feature_block(PROFILE_FEATURES[name]) if features is None and name in PROFILE_FEATURES else (features or "")
    return (f'name = "{name}"\ndescription = "{desc}"\nmodel = "{model}"\nmodel_reasoning_effort = "{effort}"\n'
            f'developer_instructions = """Read SUBAGENT_DUTIES.md."""\n{feats}')

CODEX_FRAGMENT = '''model_auto_compact_token_limit = 300000

[agents]
default_subagent_model = "gpt-6-luna"
default_subagent_reasoning_effort = "max"

[features]
sleep_tool = false

[features.multi_agent_v2]
min_wait_timeout_ms = 300000
default_wait_timeout_ms = 1800000
'''


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, text=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def routing_fixture(self):
        self.write("docs/engineering/AI_ORCHESTRATION.md", POLICY)
        lean = "Read, Edit, Write, Bash, Grep, Glob"
        ro = "Read, Grep, Glob"
        for name, model, effort, tools in (
            ("haiku-high", "claude-haiku-5-5", "high", None),
            ("sonnet-high", "claude-sonnet-5-5", "high", None),
            ("sonnet-high-lean", "claude-sonnet-5-5", "high", lean),
            ("opus-medium", "claude-opus-5-5", "medium", None),
            ("opus-high", "claude-opus-5-5", "high", None),
            ("opus-max", "claude-opus-5-5", "max", None),
            ("reviewer", "claude-sonnet-5-5", "high", ro + ", Bash"),
            ("verifier", "claude-sonnet-5-5", "medium", ro + ", Bash"),
            ("scout", "claude-haiku-5-5", "high", ro),
            ("Explore", "claude-haiku-5-5", "high", ro),
        ):
            extra = f"tools: {tools}\n" if tools else ""
            self.write(f".claude/agents/{name}.md", f"---\nname: {name}\nmodel: {model}\neffort: {effort}\n{extra}---\nRead SUBAGENT_DUTIES.md.\n")
        for name, _, model, effort, read_only in checker.CODEX_AGENT_ROWS:
            self.write(f".codex/agents/{name}.toml", codex_agent(name, model, effort, read_only))
        for name, _, model, effort, tools, _ in checker.GEMINI_CLI_AGENT_ROWS:
            extra = "tools:\n" + "".join(f"  - {t}\n" for t in tools) if tools else ""
            self.write(f".gemini/agents/{name}.md", f"---\nname: {name}\nmodel: {model}\neffort: {effort}\n{extra}---\nRead SUBAGENT_DUTIES.md.\n")
        for name, _, model, tools, _ in checker.ANTIGRAVITY_AGENT_ROWS:
            extra = "tools:\n" + "".join(f"  - {t}\n" for t in tools) if tools else ""
            self.write(f".agents/agents/{name}.md", f"---\nname: {name}\nmodel: {model}\nsubagent: true\n{extra}---\nRead SUBAGENT_DUTIES.md.\n")

    def test_gemini_cli_and_antigravity_agent_drift(self):
        self.routing_fixture()
        self.assertEqual(checker.check_routing(self.root), [])
        self.write(".gemini/agents/neon-high.md", "---\nname: neon-high\nmodel: gemini-4-neon\neffort: medium\n---\nRead SUBAGENT_DUTIES.md.\n")
        self.write(".gemini/agents/scout.md", "---\nname: scout\nmodel: gemini-4-hydrogen\neffort: medium\ntools:\n  - read_file\n  - write_file\n---\nRead SUBAGENT_DUTIES.md.\n")
        self.write(".gemini/agents/extra.md", "---\nname: extra\n---\nRead SUBAGENT_DUTIES.md.\n")
        self.write(".agents/agents/reviewer.md", "---\nname: reviewer\nmodel: inherit\nsubagent: true\ntools:\n  - read_file\n  - edit_file\n---\nRead SUBAGENT_DUTIES.md.\n")
        self.write(".agents/agents/neon-medium.md", "---\nname: neon-medium\nmodel: pro\nsubagent: true\n---\nRead SUBAGENT_DUTIES.md.\n")
        errors = "\n".join(checker.check_routing(self.root))
        for text in (
            "Gemini CLI preset neon-high: name/model/effort differs",
            "Gemini CLI preset scout: tools allowlist differs",
            "Gemini CLI preset scout: read-only role lists a writing tool",
            "Gemini CLI preset inventory must be exactly",
            "Antigravity preset reviewer: tools allowlist differs",
            "Antigravity preset reviewer: read-only role lists a writing tool",
            "Antigravity preset neon-medium: name/model/subagent differs",
        ):
            self.assertIn(text, errors)

    def test_codex_agent_drift(self):
        self.routing_fixture()
        self.assertEqual(checker.check_routing(self.root), [])
        self.write(".codex/agents/sol_high.toml", codex_agent("sol_high", "gpt-6.1-sol", "max"))
        self.write(".codex/agents/reviewer.toml", codex_agent("reviewer", "gpt-6.1-sol", "medium", read_only=False))
        self.write(".codex/agents/scout.toml", codex_agent("scout", "gpt-6-luna", "max", True, features="\n"))
        self.write(".codex/agents/extra.toml", 'name = "other"\n')
        self.write(".codex/agents/explorer.toml", "not = [toml")
        errors = "\n".join(checker.check_routing(self.root))
        for text in ("sol_high: model/effort differs", "reviewer: description must say read-only",
                     "scout: expected [features]", "inventory must be exactly", "extra.toml: name must equal",
                     "explorer.toml: invalid TOML"):
            self.assertIn(text, errors)

    def test_tier_one_codex_agents_keep_luna_max_routing(self):
        self.routing_fixture()
        self.assertEqual(checker.check_routing(self.root), [])
        for name in ("luna_max", "luna_max_lean"):
            path = f".codex/agents/{name}.toml"
            for model, effort in (("gpt-6.1-sol", "max"), ("gpt-6-luna", "high")):
                with self.subTest(name=name, model=model, effort=effort):
                    self.write(path, codex_agent(name, model, effort))
                    errors = checker.check_routing(self.root)
                    self.assertIn(f"Codex agent {name}: model/effort differs from policy", errors)
                    self.write(path, codex_agent(name, "gpt-6-luna", "max"))

    def test_lean_agents_disable_optional_categories(self):
        self.routing_fixture()
        self.assertEqual(checker.check_routing(self.root), [])
        for name in ("luna_max_lean", "sol_medium_lean"):
            with self.subTest(name=name):
                row = next(row for row in checker.CODEX_AGENT_ROWS if row[0] == name)
                self.write(f".codex/agents/{name}.toml",
                           codex_agent(name, row[2], row[3], features=feature_block(
                               {"apps": True, "plugins": False, "memories": False})))
                errors = checker.check_routing(self.root)
                self.assertIn(f"Codex agent {name}: expected [features] apps=false, plugins=false, memories=false", errors)

    def test_codex_profiles_reject_unverified_fields_and_malformed_types(self):
        self.routing_fixture()
        self.write(".codex/agents/luna_max.toml",
                   codex_agent("luna_max", "gpt-6-luna", "max") + "\nallowed_tools = []\n")
        errors = checker.check_routing(self.root)
        self.assertTrue(any("unsupported profile fields: allowed_tools" in error for error in errors))

        profile = codex_agent("luna_max", "gpt-6-luna", "max").replace(
            'description = "Tier role."', "description = 7")
        self.write(".codex/agents/luna_max.toml", profile)
        errors = checker.check_routing(self.root)
        self.assertTrue(any("name, description and developer_instructions must be strings" in error for error in errors))

    def test_codex_hooks_registration(self):
        self.write(".claude/hooks/usage_guard.py")
        good = {"type": "command", "command": "python3 .claude/hooks/usage_guard.py --client codex",
                "commandWindows": "python .claude/hooks/usage_guard.py --client codex"}
        events = checker.USAGE_GUARD_EVENTS
        self.write(".codex/hooks.json", json.dumps({"hooks": {e: [{"hooks": [good]}] for e in events}}))
        self.assertEqual(checker.check_codex_hooks(self.root), [])
        bad = dict(good, commandWindows="python .claude/hooks/usage_guard.py")
        self.write(".codex/hooks.json", json.dumps({"hooks": {e: [{"hooks": [bad if e == "PostToolUse" else good]}] for e in events}}))
        self.assertEqual(len(checker.check_codex_hooks(self.root)), 1)
        self.write(".codex/hooks.json", "{bad")
        self.assertIn("invalid JSON", checker.check_codex_hooks(self.root)[0])

    def skills_fixture(self):
        self.write(".agents/skills/example/SKILL.md", '---\nname: "example"\ndescription: "Synthetic skill."\n---\n')
        self.write(".claude/skills/example/SKILL.md", "---\nname: example\ndescription: Synthetic skill.\n---\nRead [canonical](../../../.agents/skills/example/SKILL.md).\n")

    def test_broken_real_link_detected_with_line_number(self):
        self.write("README.md", "# Fixture\n[broken](missing.md#fragment)\n")
        self.assertEqual(checker.check_links(self.root), ["README.md:2: broken local link: missing.md#fragment"])

    def test_fenced_code_external_fragments_and_illustrations_ignored(self):
        self.write("README.md", """```markdown
[example](missing.md)
```
~~~
[another](also-missing.md)
~~~
[external](https://example.test/missing.md)
[fragment](#future)
`docs/future.md` and `[illustrative](not-real.md)`
""")
        self.assertEqual(checker.check_links(self.root), [])

    def test_real_relative_encoded_link_checked(self):
        self.write("docs/a file.md")
        self.write("README.md", "[valid](docs/a%20file.md#section)\n[bad](docs/no%20file.md)\n")
        errors = checker.check_links(self.root)
        self.assertEqual(len(errors), 1)
        self.assertIn("docs/no%20file.md", errors[0])

    def test_adapter_metadata_and_canonical_target(self):
        self.skills_fixture()
        self.assertEqual(checker.check_skills(self.root), [])
        self.write(".claude/skills/example/SKILL.md", "---\nname: example\ndescription: Drift.\n---\n[wrong](../../../.agents/skills/other/SKILL.md)\n")
        errors = checker.check_skills(self.root)
        self.assertTrue(any("adapter description" in error for error in errors))
        self.assertTrue(any("canonical SKILL.md" in error for error in errors))

    def test_preset_and_fixed_inventory_drift(self):
        self.routing_fixture()
        self.assertEqual(checker.check_routing(self.root), [])
        path = self.root / ".claude/agents/opus-high.md"
        path.write_text(path.read_text().replace("effort: high", "effort: medium"))
        self.write(".claude/agents/extra.md", "---\nname: extra\n---\n")
        errors = checker.check_routing(self.root)
        self.assertTrue(any("opus-high" in error for error in errors))
        self.assertTrue(any("inventory" in error for error in errors))

    def test_role_preset_tools_and_read_only_drift(self):
        self.routing_fixture()
        path = self.root / ".claude/agents/scout.md"
        path.write_text(path.read_text().replace("tools: Read, Grep, Glob", "tools: Read, Grep, Glob, Write"))
        lean = self.root / ".claude/agents/sonnet-high-lean.md"
        lean.write_text(lean.read_text().replace(", Glob", ""))
        errors = checker.check_routing(self.root)
        self.assertTrue(any("scout: tools allowlist" in error for error in errors))
        self.assertTrue(any("scout: read-only role lists a writing tool" in error for error in errors))
        self.assertTrue(any("sonnet-high-lean: tools allowlist" in error for error in errors))
        self.write("docs/engineering/AI_ORCHESTRATION.md", POLICY.replace("| `verifier` | 2 | Sonnet 5.5 | medium", "| `verifier` | 2 | Sonnet 5.5 | high"))
        self.assertTrue(any("role-preset table" in error for error in checker.check_routing(self.root)))

    def test_optional_config_fixed_defaults_and_invalid_toml(self):
        self.routing_fixture()
        self.write("presets/codex-config.toml", CODEX_FRAGMENT)
        self.assertEqual(checker.check_routing(self.root), [])
        old_sol_defaults = CODEX_FRAGMENT.replace('"gpt-6-luna"', '"gpt-6.1-sol"').replace('"max"', '"medium"')
        self.write("presets/codex-config.toml", old_sol_defaults)
        self.assertTrue(any("fixed gpt-6-luna / max" in error for error in checker.check_routing(self.root)))
        self.write("presets/codex-config.toml", CODEX_FRAGMENT.replace('"max"', '"high"'))
        self.assertTrue(any("fixed gpt-6-luna / max" in error for error in checker.check_routing(self.root)))
        self.write("presets/codex-config.toml", 'model = "unterminated')
        self.assertTrue(any("invalid TOML" in error for error in checker.check_routing(self.root)))

    def test_source_fragment_rejects_main_session_count_and_permission_settings(self):
        self.routing_fixture()
        for fragment in (
            'model = "gpt-6.1-sol"\nmodel_reasoning_effort = "medium"\n',
            'model = "gpt-6.1-terra"\n' + CODEX_FRAGMENT,
            CODEX_FRAGMENT + 'max_threads = 4\n',
            'approval_policy = "never"\n' + CODEX_FRAGMENT,
            'sandbox_mode = "workspace-write"\n' + CODEX_FRAGMENT,
            CODEX_FRAGMENT + '[permissions]\nnetwork = true\n',
            CODEX_FRAGMENT.replace('limit = 300000', 'limit = 900000'),
            CODEX_FRAGMENT.replace('sleep_tool = false', 'sleep_tool = true'),
            CODEX_FRAGMENT.replace('min_wait_timeout_ms = 300000', 'min_wait_timeout_ms = 10000'),
        ):
            with self.subTest(fragment=fragment):
                self.write("presets/codex-config.toml", fragment)
                self.assertTrue(any("expected only the 300k compaction limit" in error for error in checker.check_routing(self.root)))

    def test_policy_drift_detected_even_when_preset_is_also_changed(self):
        self.routing_fixture()
        self.write("docs/engineering/AI_ORCHESTRATION.md", POLICY.replace("gpt-6-luna", "gpt-6-other").replace("Sonnet 5.5", "Sonnet 6.0"))
        errors = checker.check_routing(self.root)
        self.assertTrue(any("Codex policy" in error for error in errors))
        self.assertTrue(any("Claude policy" in error for error in errors))

    def test_context_budget_profile_pointer_and_ignore_rule(self):
        self.write("templates/AGENTS.md", "x" * 100)
        self.write(".claude/agents/a.md", "---\nname: a\n---\nRead SUBAGENT_DUTIES.md.\n")
        self.write(".gitignore", ".agent-local/\n")
        self.assertEqual(checker.check_context(self.root), [])
        self.write("templates/AGENTS.md", "x" * 9000)
        self.write(".claude/agents/a.md", "---\nname: a\n---\nRead the common sections.\n")
        self.write(".gitignore", "node_modules/\n")
        errors = checker.check_context(self.root)
        self.assertEqual(len(errors), 3, errors)

    def test_hook_settings_must_be_valid_registered_and_point_at_existing_files(self):
        import json
        events = ("SessionStart", "UserPromptSubmit", "SubagentStart", "SubagentStop", "PostToolUse")
        command = 'g="$CLAUDE_PROJECT_DIR/.claude/hooks/usage_guard.py"; o=$(python -I -S "$g" 2>/dev/null) || o=$(python3 -I -S "$g" 2>/dev/null) || o=; printf %s "$o"; exit 0'
        entry = [{"hooks": [{"type": "command", "command": command}]}]
        self.assertEqual(checker.check_hooks(self.root), [], "no settings file: nothing to check")
        self.write(".claude/hooks/usage_guard.py", "")
        self.write(".claude/settings.json", json.dumps({"hooks": {e: entry for e in events}}))
        self.assertEqual(checker.check_hooks(self.root), [])
        self.write(".claude/settings.json", json.dumps({"hooks": {e: entry for e in events[:-1]}}))
        self.assertEqual(checker.check_hooks(self.root), [".claude/settings.json: usage_guard.py is not registered for PostToolUse"])
        (self.root / ".claude/hooks/usage_guard.py").unlink()
        self.write(".claude/settings.json", json.dumps({"hooks": {"PostToolUse": entry}}))
        self.assertEqual(len(checker.check_hooks(self.root)), 1)
        self.write(".claude/settings.json", "{not json")
        self.assertIn("invalid JSON", checker.check_hooks(self.root)[0])

    def test_source_settings_must_set_300k_auto_compaction(self):
        import json
        self.write("presets/codex-config.toml", CODEX_FRAGMENT)
        self.write(".claude/settings.json", json.dumps({"hooks": {}}))
        self.assertEqual(checker.check_hooks(self.root), ['.claude/settings.json: expected "autoCompactWindow": 300000'])
        self.write(".claude/settings.json", json.dumps({"autoCompactWindow": 300000, "hooks": {}}))
        self.assertEqual(checker.check_hooks(self.root), [])

    def test_skill_script_reference_must_exist_in_skill(self):
        self.write(".agents/skills/s/SKILL.md", "Run `python .agents/skills/s/scripts/tool.py`.\n")
        self.assertEqual(len(checker.check_skill_scripts(self.root)), 1)
        self.write(".agents/skills/s/scripts/tool.py")
        self.assertEqual(checker.check_skill_scripts(self.root), [])

    def test_payload_sources_and_validation_do_not_mutate_tree(self):
        self.routing_fixture()
        self.skills_fixture()
        self.write("presets/codex-config.toml", CODEX_FRAGMENT)
        self.write(".gitignore", ".agent-local/\n")
        for source in checker.REQUIRED_SOURCES:
            path = self.root / source
            if source.endswith("/"):
                path.mkdir(parents=True, exist_ok=True)
            elif not path.exists():
                self.write(source, ('{"autoCompactWindow": 300000}' if source == ".claude/settings.json" else "{}")
                           if source.endswith(".json") else "")
        inventory = "| Source | Destination | Purpose |\n| --- | --- | --- |\n"
        inventory += "".join(f"| `{source}` | Same path | Fixture |\n" for source in sorted(checker.REQUIRED_SOURCES))
        self.write("README.md", inventory)
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(checker.validate(self.root), [])
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        (self.root / "GEMINI.md").unlink()
        self.assertTrue(any("does not exist: GEMINI.md" in error for error in checker.check_payload(self.root)))


if __name__ == "__main__":
    unittest.main()
