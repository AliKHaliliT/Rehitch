# rehitch

## What it does

`rehitch` converts local AI coding-assistant sessions across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode without dropping chronological turn order, tool exchanges, reasoning summaries, model transitions, subagent runs, artifacts, or project memories.

## Why it is shaped this way

Instead of maintaining pairwise format-to-format mappers across sixteen routes, every adapter speaks one canonical domain timeline. Non-native events ride inline inside base64url-backed `<rehitch-origin>` and `<rehitch-event>` XML blocks, while foreign tool calls adopt deterministic `rehitch__<source_harness>__<tool>` identifiers that unwrap cleanly across multi-hop transfers.

## Prerequisites

- Python `>=3.14`
- Git `>=2.39`
- `uv` (recommended) or `pip`

## Quick start

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest
```

## CLI commands

| Command | Purpose |
|---|---|
| `rehitch` | Interactive cross-platform picker prioritizing current-directory sessions |
| `rehitch providers [--json]` | Report detected harnesses, CLI versions, and resolved OS store paths |
| `rehitch list [--harness H] [--cwd DIR]` | List discoverable sessions ordered newest first |
| `rehitch inspect <target> [--verbose]` | Inspect turn counts, models used, tokens, and boundary status |
| `rehitch transfer <target \| --latest> --to <H>` | Convert a session with full provenance and read-back parity verification |
| `rehitch catalog refresh` / `search <query>` | Refresh and query incremental SQLite session metadata |
| `rehitch init [--uninstall] [--dry-run]` | Install or safely remove managed `/rehitch` skill files |

## Configuration

| Environment variable | Overrides |
|---|---|
| `REHITCH_DATA_HOME` | SQLite session catalog, overflow archives, and staged OpenCode bundles |
| `CLAUDE_CONFIG_DIR` | Claude Code configuration root (`~/.claude` default) |
| `CODEX_HOME` | Codex CLI rollout store (`~/.codex` default) |
| `ANTIGRAVITY_CLI_HOME` | Antigravity CLI SQLite conversations store |
| `ANTIGRAVITY_HOME` | Antigravity brain and knowledge store |
| `OPENCODE_DB_PATH` | OpenCode local SQLite file |
| `OPENCODE_CONFIG_DIR` | OpenCode user config and skills folder |

## Testing and verify

```bash
.venv/bin/python scripts/audit_docs.py --selftest
.venv/bin/python scripts/cut_edition.py --selftest
.venv/bin/python scripts/audit_docs.py
.venv/bin/ruff check .
.venv/bin/lint-imports
.venv/bin/mypy src tests
.venv/bin/pytest
```

## Architecture at a glance

The `src/rehitch/` package isolates pure domain schemas and port protocols from normalization, window fitting, and provenance services, cross-platform filesystem and SQLite adapters, harness adapters, and the public engine and CLI facade.

## Documentation and conventions

Follow [AGENTS](AGENTS.md) for verification commands, architecture maps, invariants, and immutable decision records.

## Status

Implemented across all architectural layers: pure domain models and provenance grammar, offline boundary trimming and archival window fitting, bidirectional Claude Code, Codex, Antigravity, and OpenCode adapters, incremental SQLite catalog, `/rehitch` skill installer, and public CLI facade.

## License

Released under the [MIT License](LICENSE). Clean-room schema references are credited in [NOTICE](NOTICE).
