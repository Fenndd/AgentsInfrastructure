# AI Development Infrastructure

A reusable process template for AI-assisted software development with Claude Code, Codex, Gemini CLI and Antigravity (AGY).

- **Problem:** AI coding agents work well only with clear rules, task boundaries and verification. Writing these rules again for every repository leads to drift between projects.
- **What it provides:** one canonical set of repository rules, a task format with acceptance criteria, a development and review workflow, model and effort routing for subagents, six portable skills, and an automatic usage-limit checkpoint hook.
- **How it is used:** the agent transfers the payload into a product repository on request and records a provenance receipt there. A standard-library Python checker verifies links, adapter drift and preset consistency (see [Maintenance and Verification](#maintenance-and-verification)).

Own content is MIT-licensed ([LICENSE](LICENSE)); bundled third-party skills keep their licenses ([NOTICE.md](NOTICE.md)).

This folder is the source template for the user's AI-assisted development infrastructure. Maintain reusable instructions and processes here, then transfer them to an existing or new project when the user requests it. No concrete product is developed here.

The infrastructure contains shared repository rules, task and verification workflows, task-based model routing, Claude Code, Codex, Gemini CLI and Antigravity model/effort presets, reusable skills, and a usage guard hook for Claude Code and Codex. An optional Codex configuration fragment supplies executor defaults in compatible clients. It does not install clients, configure accounts, or enable tools and permissions. Active user and session instructions take precedence.

## Transfer Payload

Paths in the destination are relative to its project root.

| Source | Destination | Purpose |
| --- | --- | --- |
| `templates/AGENTS.md` | `AGENTS.md` | Shared rules; merge with an existing project's rules |
| `CLAUDE.md` | `CLAUDE.md` | Claude entrypoint to `AGENTS.md` |
| `GEMINI.md` | `GEMINI.md` | Gemini entrypoint to `AGENTS.md` |
| `.agents/skills/` | `.agents/skills/` | Canonical skills, references, metadata, and included licenses (discovered natively by Codex, Gemini CLI and Antigravity) |
| `.agents/agents/` | `.agents/agents/` | Antigravity (AGY) custom subagents: roleless tier presets (full and lean) and read-only role presets mapped to Antigravity model tiers |
| `.gemini/agents/` | `.gemini/agents/` | Gemini CLI custom subagents: roleless tier presets (full and lean), read-only role presets, and a `codebase_investigator` override |
| `.claude/skills/` | `.claude/skills/` | Thin adapters to the canonical skills |
| `.claude/agents/` | `.claude/agents/` | Roleless tier presets (including a lean code worker), read-only role presets, and an `Explore` override |
| `.claude/hooks/` | `.claude/hooks/` | Usage guard: hook, detached `/usage` reader and one-time setup script (the reader is Windows-only) |
| `.claude/settings.json` | `.claude/settings.json` | Registers the usage guard hook and sets 300k auto-compaction (`autoCompactWindow`); merge into an existing file without dropping its hooks |
| `.codex/agents/` | `.codex/agents/` | Codex custom agents: roleless tier presets, Luna and Sol lean workers, read-only role presets, and an `explorer` override |
| `.codex/hooks.json` | `.codex/hooks.json` | Registers the same usage guard for Codex (`--client codex`, readings from Codex's own session logs); merge without dropping existing hooks |
| `presets/codex-config.toml` | Merge into `.codex/config.toml` only when compatible | Optional working-default executor settings, 300k auto-compaction and blocking agent waits; preserve unrelated settings |
| `docs/engineering/AI_ORCHESTRATION.md` | Same path | Delegation tiers, model preferences, context handoff, verification |
| `docs/engineering/SUBAGENT_DUTIES.md` | Same path | The only policy file an executor reads: duties, compact structured result, usage checkpoint format, data handling |
| `docs/engineering/USAGE_GUARD.md` | Same path | Automatic checkpoint before the 5-hour usage limit and resume from checkpoints: mechanism, one-time setup, verified facts, limits |
| `docs/engineering/DEVELOPMENT_WORKFLOW.md` | Same path | From request to result, checks, decisions, handoff |
| `docs/engineering/TASK_FORMAT.md` | Same path | Milestones, task files, dependencies, acceptance and status format |
| `.editorconfig` | `.editorconfig` | Shared text-formatting defaults; merge with existing settings |
| `.gitattributes` | `.gitattributes` | Text and line-ending defaults; merge with existing settings |
| `.gitignore` | Merge relevant rules into `.gitignore` | Local secrets, client overrides, worktrees, `.agent-local/` artifacts, personal editor state |

Do not copy this folder's root `AGENTS.md`, `README.md`, `templates/` or `presets/` directories, `scripts/`, or [transfer procedure](docs/engineering/INFRASTRUCTURE_TRANSFER.md) into a product as product files. They govern and verify the infrastructure source. The contents of `templates/AGENTS.md` become the destination's root rules; the optional preset is merged into its listed destination rather than copied as a directory. Create a destination provenance receipt as described in the transfer procedure; no destination history belongs here.

## Included Skills

| Skill | Purpose |
| --- | --- |
| `model-routing` | Delegate coherent results, schedule parallel or sequential stages, and choose a justified tier with bounded handoffs |
| `command-digest` | Project-local capture of noisy commands: full logs, bounded summaries, wrappers grown from each project's own observations (`scripts/digest.py`) |
| `review-checkpoint` | Resumable per-reviewer and per-module review results with stale detection, compact reports and independent verification (`scripts/checkpoint.py`) |
| `session-teacher` | Guided understanding of a development session when requested |
| `security-best-practices` | Explicitly requested security guidance or reviews for supported languages/frameworks |
| `security-threat-model` | Explicitly requested, repository-grounded threat modeling |

Each skill's `SKILL.md` defines its trigger and workflow. Installation alone does not start a review, a teaching session, or a subagent. Framework-specific security references are reusable guidance, not a required product stack.

The two tool-backed skills use only the Python 3.9+ standard library from inside their skill directories, are copied with `.agents/skills/`, and need no per-project setup; without Python their instructions degrade to ordinary commands. Local artifacts go to `.agent-local/` (ignored by Git, retained 14 days / 50 MB for logs). Only the six listed skills are bundled. User-global skills or plugins available in the maintainer's session are not transferred or guaranteed in a destination. Discover the actual skill catalog there; add another portable skill only for a demonstrated reusable need, with its canonical resources and adapters.

The orchestrator and working executor have distinct responsibilities. The working defaults are GPT-6 Luna max for Codex and Gemini 4 Hydrogen medium for Gemini bounded implementation with known contracts/checks, and Sonnet 5.5 high for Claude engineering work. Codex Sol medium and Gemini Neon medium may directly execute diagnosis, design or substantive implementation for an explicit advantage exception, without a tier-1 trial, and remain the independent reviewer/verifier models; Claude Haiku 5.5 high remains for collection and mechanical work; [AI_ORCHESTRATION.md](docs/engineering/AI_ORCHESTRATION.md) owns orchestrator settings, model tables, tier gates, and launch details. The Claude tier presets are `haiku-high`, `sonnet-high`, `sonnet-high-lean`, `opus-medium`, `opus-high`, and `opus-max`; the predeclared role presets are `reviewer`, `verifier`, `scout`, and an `Explore` override. The Codex custom agents are: `luna_max`, `luna_max_lean`, `sol_medium`, `sol_medium_lean`, `sol_high`, `astra_high`, and the roles `reviewer`, `verifier`, `scout`, and an `explorer` override. The Gemini CLI custom agents in `.gemini/agents/` are `hydrogen-medium`, `hydrogen-medium-lean`, `neon-medium`, `neon-medium-lean`, `neon-high`, `carbon-high`, and the roles `reviewer`, `verifier`, `scout`, and a `codebase_investigator` override; Antigravity provides the matching roleless and role presets in `.agents/agents/` mapped to its `flash` / `inherit` / `pro` tiers. Both Gemini CLI and Antigravity discover `.agents/skills/` natively, so no `.gemini/skills/` adapters are needed. Lean profiles in Codex disable the apps, plugins and memories categories; other parent-inherited tools, including MCP, remain. Codex has no per-call tools, config or MCP parameter, and custom-agent feature flags cannot add one selected capability. Select model tier independently of tool requirements. Name the concrete needed capability and any skill in the brief; those instructions do not grant or isolate tools. Where the client supports native per-child capability additions, request only what is needed and avoid combinatorial profiles. Check child-visible access before widening; if a capability is unavailable through narrower existing access, a full same-tier profile may provide it, with the explicit limitation that this broadens inherited tools. Tool needs alone do not change the tier or justify tier 2. Select coherent assignments before scheduling them; dependent stages may be delegated sequentially. Most assignments are tier 1 or tier 2; stronger models answer one narrow question each, then ordinary follow-up returns to the working default. There is no prescribed agent count or artificial limit.

Check actual session capabilities and relevant overrides before launching. Stored preferences and optional defaults do not prove which settings executed or override client restrictions. The Codex `config.toml` fragment is kept outside `.codex/` so maintaining this source does not silently activate project settings; `.codex/agents/` only offers agents, and Codex runs `.codex/hooks.json` only after the user reviews and trusts it.

## Usage

Ask the agent to transfer or update this infrastructure in a named destination project. Follow [INFRASTRUCTURE_TRANSFER.md](docs/engineering/INFRASTRUCTURE_TRANSFER.md) for both new and existing projects.

Inspect and merge existing instructions and settings. Preserve project-specific facts, work in progress, unrelated skills, and existing permissions. Add only confirmed destination-specific context pointers to `AGENTS.md`. Requirements, decisions, status, roadmap, and tasks are created or adapted for the destination's actual work; no product backlog is bundled here.

Updates to this source do not automatically update other projects. Changes made for one destination do not become shared policy unless the user requests that change to the source.

## Maintenance and Verification

Edit the canonical skill or shared process and retain thin client adapters. Keep third-party references, attribution, and included licenses with their skills. Do not import personal/global configuration as mandatory project policy.

For documentation and infrastructure changes, inspect the changed content, resolve relative local links, compare adapter skill names and descriptions with their canonical files, and check preset/routing consistency. For a transfer, also inspect the destination diff and run its existing relevant checks when affected.

The optional source-only [static checker](scripts/validate_infrastructure.py) uses Python 3.11+ and its standard library. Python is not required to use or transfer the instructions. From this source root:

```powershell
python -B scripts/validate_infrastructure.py
python -B -m unittest discover -s scripts -p 'test_*.py' -v
```

The [checker tests](scripts/test_validate_infrastructure.py), [command-digest tests](scripts/test_command_digest.py), [review-checkpoint tests](scripts/test_review_checkpoint.py) and the [two-installation test](scripts/test_install_integration.py) use disposable synthetic fixtures to verify detection of broken links, metadata/configuration drift, and accidental mutation. These are infrastructure checks, not a product runtime test suite. The checker does not establish client loading, model execution, or effective usage savings. Evaluation procedures, measurement tools and research notes for improving the infrastructure live in the `research` branch, not in `master`. Report actual checks and limitations.

The [usage guard](docs/engineering/USAGE_GUARD.md) hooks and reader are payload; their tests ([`test_usage_guard.py`](scripts/test_usage_guard.py), [`test_usage_reader.py`](scripts/test_usage_reader.py)) are source-only, offline, and use synthetic readings, sessions and screens. They never start the CLI.
