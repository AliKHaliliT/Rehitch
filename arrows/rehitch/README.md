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

Phase 0 Keel bootstrap established with clean offline skeleton and platform-agnostic import guard. Full domain schemas, transfer pipeline, and four-harness adapters follow in ordered branches.

## License

Released under the [MIT License](LICENSE). Clean-room schema references are credited in [NOTICE](NOTICE).
