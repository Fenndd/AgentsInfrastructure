# Transferring the AI Infrastructure

This procedure belongs to the infrastructure source. Use it when the user requests installation or an update in a particular destination. The source [README](../../README.md) owns the payload inventory.

## Inspect the Destination

1. Confirm the requested destination and inspect its current files, applicable instructions, and Git state if it is a repository. For a new folder, verify that it is the intended location before creating files.
2. Read existing `AGENTS.md`, client entrypoints, relevant skills/presets, process documents, and text/Git configuration that the payload would affect. Check nested instructions for affected paths.
3. Identify the actual project's requirements, architecture records, setup/check commands, and workflow if they exist. Do not use facts from another project or invent missing facts.
4. Separate reusable infrastructure from destination-specific decisions. Resolve material contradictions with the user's current request; do not silently discard existing rules or unfinished work.
5. Look for a prior transfer receipt at the destination's `docs/engineering/INFRASTRUCTURE_PROVENANCE.md`. When its baseline is available, compare three versions for affected paths: that prior source baseline, the latest requested source, and the current destination. Distinguish upstream changes from destination adaptations before merging. If the baseline or receipt is missing, say so and compare the available source and destination directly; do not reconstruct an unverified baseline.

The transfer request authorizes the necessary local infrastructure edits. It does not by itself authorize committing, pushing, publishing, deleting existing work, changing permissions, or installing external tools.

## Apply the Payload

1. Use `templates/AGENTS.md` as the shared baseline for the destination's root `AGENTS.md`. Merge existing project rules and add relevant, verified context pointers. Do not copy the infrastructure source's root `AGENTS.md`.
2. Copy or merge only the payload paths listed in the source README. Preserve unrelated destination files. When an infrastructure file already differs, compare its behavior and rationale before editing; do not replace directories wholesale.
3. Keep `.agents/skills/` canonical, including the `scripts/` inside `command-digest` and `review-checkpoint`; copy them whole. Do not pre-populate `.agents/command-wrappers.json` or `.agent-local/`: wrappers grow from the destination's own command observations. Retain each skill's supporting references, metadata, and licenses. Keep `.claude/skills/` as thin entrypoints with matching names and descriptions and working relative paths.
4. Retain the Claude presets in `.claude/agents/` (roleless tier presets including `sonnet-high-lean`, the role presets, and the `Explore` override) and keep their tier, fixed model version, effort, and tool allowlists consistent with the orchestration policy. Preserve unrelated presets; if the destination already defines an agent named `Explore`, keep it and record the choice. If destination constraints require different routing, record the deliberate adaptation without changing the source implicitly.
   Likewise retain the Codex custom agents in `.codex/agents/` (one TOML file per agent, `name` equal to the file name), including the full and lean Luna and Sol-medium agents, the Sol-high and Astra agents, and the role agents, consistent with the Codex agent table. Lean profiles disable apps, plugins and memories categories; other parent-inherited tools, including MCP, remain. Codex has no per-call tools, config or MCP parameter, and feature flags cannot add a selected capability. Name the concrete needed capability and any skill in the brief; those instructions do not grant or isolate tools. If a capability is missing, check child-visible inherited access before widening. A full same-tier agent may provide a needed capability unavailable through narrower access, with the explicit limitation that this broadens inherited tools. Preserve unrelated agents, and if the destination already defines `explorer`, `reviewer`, `verifier` or `scout`, keep it and record the choice.
   For Gemini, retain the Gemini CLI presets in `.gemini/agents/` (roleless full/lean Hydrogen and Neon presets, `neon-high`, `carbon-high`, and read-only `reviewer`, `verifier`, `scout`, and `codebase_investigator`) and the Antigravity presets in `.agents/agents/` (`hydrogen-medium`, `hydrogen-medium-lean`, `neon-medium`, `neon-medium-lean`, `neon-high`, `carbon-high`, `reviewer`, `verifier`, `scout`), consistent with the Gemini tables in `AI_ORCHESTRATION.md`. Both Gemini CLI and Antigravity discover `.agents/skills/` natively, so do not create `.gemini/skills/` duplicates. Preserve unrelated presets; if the destination already defines `codebase_investigator`, `reviewer`, `verifier` or `scout`, keep it and record the choice.
5. Merge `CLAUDE.md` and `GEMINI.md` so they include the shared rules once and retain any valid destination-specific instructions.
6. Install the usage guard ([USAGE_GUARD.md](USAGE_GUARD.md)): copy `.claude/hooks/` whole, and merge the hook entries of `.claude/settings.json` into the destination's `.claude/settings.json` for `SessionStart`, `UserPromptSubmit`, `SubagentStart`, `SubagentStop` and `PostToolUse`, keeping its existing hooks, permissions and other settings. Also set `"autoCompactWindow": 300000` unless the destination deliberately keeps another value, and remove `CLAUDE_CODE_AUTO_COMPACT_WINDOW` or `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` from its `env` only with the user's agreement, because they override it. The command runs through a POSIX shell (Git Bash on Windows) and tries `python`, then `python3`; with neither, or on any error, it prints nothing and exits 0. The hook is silent until a reading exists: on Windows, with the user's consent, run `python .claude/hooks/setup_usage_reader.py --dry-run` and then the same command without `--dry-run` once per machine. It builds a user-level venv with pinned packages and takes one `/usage` reading from the signed-in CLI in a probe folder; if the CLI does not trust that folder it prints a manual step, which the user performs. Never edit `~/.claude.json` or answer the trust dialog for the user. A machine that already ran the setup needs no second run. On other operating systems the hook stays silent and the setup does nothing.
   For Codex, merge the entries of `.codex/hooks.json` into the destination's `.codex/hooks.json` (or, if it keeps hooks inline in `.codex/config.toml`, into that file only: one format per layer) for the same five events, keeping existing hooks. They run the same `.claude/hooks/usage_guard.py` with `--client codex`, so `.claude/hooks/` is copied even for a Codex-only destination. No setup is needed: the reading comes from Codex's own session logs. Codex loads project hooks only for a trusted project and runs them only after the user reviews and trusts them (`/hooks`); leave that review to the user.
7. Merge `.editorconfig`, `.gitattributes`, and `.gitignore` without losing existing rules, exceptions, or binary-file handling. Do not add stack-specific ignores without evidence from the destination.
8. Adapt process-document references only as needed for the destination's confirmed conventions. Preserve existing requirements, ADRs, tasks, roadmap, and current status. Do not create fictitious tasks or completion records just to match a template.
9. The optional `scripts/validate_infrastructure.py` and its `scripts/test_*.py` tests remain source-only maintenance helpers, use the Python standard library, and are not transfer payload. Do not copy them into a product merely to make its infrastructure complete.
10. Install `presets/codex-config.toml` as the destination's `.codex/config.toml` only when the destination uses a supporting Codex client and a compatibility and merge check succeeds. Inspect existing project configuration first; preserve unrelated settings. Retain the GPT-6 Luna / max executor default when installing the template. The project config takes effect only when the user's Codex client trusts the project; do not add trust entries to global configuration for the user. Do not change global configuration, permissions, sandbox or approval settings, or agent-count limits as part of this optional config. If unsupported or conflicting, leave the optional template uninstalled and record why.
11. Review files retired from the latest source against the prior receipt and current destination. They may contain destination work or still serve a purpose. Report retirement candidates and the chosen disposition; do not automatically delete them or unrelated files.
12. Create or update the destination's `docs/engineering/INFRASTRUCTURE_PROVENANCE.md` with the source baseline, the paths actually installed or merged, deliberate adaptations, omitted optional paths, and verification results. Use the example below as a format, not as a receipt to create in this source folder.

Do not transfer product source, dependencies, runtime configuration, `.env` values, credentials, datasets, models, caches, session records, Git history, or personal client settings as part of this infrastructure. Do not change the source project during a transfer unless the user also requests that change.

## Destination Transfer Receipt

The receipt records what was transferred and supports later comparisons. A source revision identifies a baseline; it does not prove that an AI client loaded instructions, honored configuration, or executed the requested model. Record observed client behavior separately when it was actually checked. If the source has uncommitted changes, record the base revision and that fact with a description of the transferred differences; do not describe a revision alone as the exact installed source.

Example to adapt in the destination, using actual values and installed paths:

```markdown
# Infrastructure Provenance

- Transfer date: <actual date>
- Source: <canonical source identity>
- Source baseline: <revision or version; note uncommitted differences if any>
- Prior installed baseline: <revision/version, or unavailable>

## Installed or Merged Paths

| Source path | Destination path | Outcome |
| --- | --- | --- |
| templates/AGENTS.md | AGENTS.md | Merged shared rules with existing project rules |
| <actual source path> | <actual destination path> | <installed, merged, or updated> |

List the complete installed payload, including actual skill and adapter paths.

## Deliberate Adaptations and Omissions

- <destination-specific adaptation and reason>
- <optional path omitted and reason, or none>
- <retired path reviewed and disposition, or none>

## Verification

- <actual content, link, consistency, and diff checks and results>
- Client loading/configuration execution: <observed evidence, or not verified>
```

## Verify and Report

- Review the final destination diff, or compare affected files if Git is unavailable. Confirm that unrelated work and project-specific rules are preserved.
- Verify local links and client includes from their destination locations. Separate literal example paths and optional future documents from required files.
- Compare each Claude skill adapter's `name` and `description` with its canonical skill, and check that the canonical target and referenced resources exist.
- Check tier/model/effort consistency across the orchestration tables, model-routing entrypoints, and Claude, Gemini CLI and Antigravity presets (including read-only tool allowlists and `SUBAGENT_DUTIES.md` pointers). Check current tool capabilities if actual execution is requested; copied preferences alone are not execution evidence.
- For Codex, check that `.codex/agents/*.toml` parse as TOML with the policy's model and effort and that `.codex/hooks.json` is valid JSON registering `usage_guard.py --client codex`; piping a synthetic `PostToolUse` input into `python -I -S .claude/hooks/usage_guard.py --client codex` exits 0. Say whether the user trusted the hooks; Codex loading and the hook firing inside subagents are not verified by these checks.
- If the optional Codex configuration was installed, verify the supported project configuration location and syntax, the merged diff, and its Luna / max executor default. Distinguish configuration presence from observed client loading and effective execution settings.
- For the usage guard, confirm the merged `.claude/settings.json` is valid JSON and still holds the destination's other hooks, that each registered hook file exists, and that piping a synthetic `PostToolUse` input into `python -I -S .claude/hooks/usage_guard.py` exits 0 with no output when no reading exists. Say whether the one-time setup was run, deferred or skipped (non-Windows).
- Run `python -B .agents/skills/command-digest/scripts/digest.py list` in the destination (expects empty wrappers and candidates) and confirm `.agent-local/` is ignored by Git, when Python is available.
- Search changed infrastructure for stale source-project names, absolute local paths, product-specific requirements, and task/status history.
- Run existing relevant destination checks if affected. For an instructions-only transfer, content, link, consistency, and diff checks are normally sufficient.
- Verify that the provenance receipt matches the actual installed paths and adaptations, identifies the source accurately, and records any missing prior baseline. Review retirement candidates explicitly; do not treat absence from the newest payload as deletion authority.
- Report what was installed or merged, deliberate adaptations, actual checks and results, and anything not verified. Do not claim that an AI client loaded the files or that a preset executed unless that was observed.

Future synchronization is another explicit transfer/update request. Use the prior receipt's source baseline when available to compare baseline, latest source, and current destination again; do not assume that the destination has stayed unchanged. Preserve prior transfer evidence when updating the receipt rather than silently replacing the identity of the installed baseline.
