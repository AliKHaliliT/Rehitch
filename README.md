# rehitch-inquiry

## What it does

This repository investigates lossless local session conversion across four AI coding harnesses: Claude Code, OpenAI Codex, Google Antigravity, and OpenCode. It pairs an empirical claim ledger with [rehitch](arrows/rehitch/README.md), an installable cross-platform Python CLI and library that transfers local sessions across all sixteen source-to-target routes while keeping chronological turn order, tool records, reasoning summaries, state transitions, subagent runs, artifacts, memories, and interrupted-turn notices intact.

## Why it is shaped this way

Cross-harness converters traditionally fail either by dropping non-native events or by maintaining brittle pairwise translation tables across every pair of harnesses. Here the inquiry separates empirical storage-format questions and verified claims at the root from a hexagonal Keel implementation arrow inside `arrows/rehitch/`.

## Prerequisites

- Python `>=3.14`
- Git `>=2.39`
- `uv` (recommended) or `pip` for creating an isolated virtual environment inside `arrows/rehitch/`

## Quick start

```bash
cd arrows/rehitch
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest
```

## Configuration

| Variable | Scope | Default behavior |
|---|---|---|
| `REHITCH_DATA_HOME` | host SQLite catalog, overflow archives, OpenCode bundles | `$XDG_DATA_HOME/rehitch`, `~/Library/Application Support/rehitch`, or `%LOCALAPPDATA%\rehitch` |
| `CLAUDE_CONFIG_DIR` | Claude Code local project and memory store | `~/.claude` or `%USERPROFILE%\.claude` |
| `CODEX_HOME` | Codex local rollouts and memory store | `~/.codex` or `%USERPROFILE%\.codex` |
| `ANTIGRAVITY_CLI_HOME` | Antigravity CLI SQLite conversations | `~/.gemini/antigravity-cli` or `%USERPROFILE%\.gemini\antigravity-cli` |
| `ANTIGRAVITY_HOME` | Antigravity brain and knowledge store | `~/.gemini/antigravity` or `%USERPROFILE%\.gemini\antigravity` |
| `OPENCODE_DB_PATH` | OpenCode local SQLite database | `$XDG_DATA_HOME/opencode/opencode.db` or `%LOCALAPPDATA%\opencode\opencode.db` |
| `OPENCODE_CONFIG_DIR` | OpenCode skills and user config | `$XDG_CONFIG_HOME/opencode` or `%APPDATA%\opencode` |

## Testing and audit

```bash
python scripts/audit_inquiry.py --selftest
python scripts/cut_edition.py --selftest
python scripts/audit_inquiry.py
```

Run the Keel package checks inside `arrows/rehitch/` after modifying implementation files.

## Architecture at a glance

Root `docs/` holds the inquiry questions, source bibliography, claim records, and arrow manifest. Under `arrows/rehitch/`, the Python package isolates domain schemas and port protocols from filesystem, SQLite, protobuf, harness, and CLI adapters behind `import-linter` contracts.

## Documentation and conventions

Start at [AGENTS](AGENTS.md) for the complete map of rule documents, living state, and immutable records.

## Status

Local four-harness implementation and offline verification complete under the `Quiver` and `Keel` templates pinned at commit `4cf0d0bf15681a402ad90f53e3f6bc9508d52b5d`, settling claims `0005` through `0008`. Cloud/remote stores remain out of scope for this inquiry.

## License

Code in [arrows/rehitch](arrows/rehitch/README.md) is distributed under [the MIT License](arrows/rehitch/LICENSE).
