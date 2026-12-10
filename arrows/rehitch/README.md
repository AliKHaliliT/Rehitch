# rehitch

A deterministic local session converter that transfers AI coding-assistant histories across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode without losing chronological order or non-native provenance.

Built from [Keel](https://github.com/AliKHaliliT/My-Styles/tree/main/Keel), the package template of the My-Styles family, and hosted as an arrow of the [Rehitch](../../) inquiry. It carries Keel's hexagonal architecture, strict import contracts, offline test suite, and documentation spine whole under this arrow's own jurisdiction. Local session stores across Linux, macOS, and Windows are in scope; cloud and remote session sync stay outside this package.

## The Philosophy: Why Does This Exist?

Developers switch coding assistants mid-task when hitting rate limits, changing models, or moving between an IDE agent and a terminal CLI. Existing session converters force a bad choice: drop non-native records such as reasoning summaries, subagent runs, artifacts, and mid-session model changes, or maintain brittle pairwise tool-mapping tables across every pair of harnesses.

rehitch takes a third stance. Every harness adapter speaks one canonical domain timeline, non-native records travel inline in a single base64url-backed XML envelope grammar, and cross-harness tool calls carry deterministic `rehitch__<source_harness>__<tool>` identifiers that unwrap cleanly on later hops. Transfers run offline, verify read-back parity before committing, and roll back byte for byte if verification disagrees.

## The Domain: Cross-Harness Session Portability

Each local coding harness persists conversation state in an incompatible storage model with edge cases that naive converters break:

- **Branched graphs and compaction loops:** Claude Code stores append-only JSONL linked by `uuid` and `parentUuid` with `compact_boundary` logical back-edges, sidecar subagent transcripts, task-list JSON files, plan files, and auto-loaded `MEMORY.md` files bounded to 200 lines.
- **Dual rollout streams:** OpenAI Codex rollouts arrive in either `legacy` or ordinal-checked `paginated` stream layouts with separate `event_msg`, `response_item`, `turn_context`, `update_plan`, and sibling subagent rollouts.
- **Protobuf over WAL SQLite:** Google Antigravity stores CLI steps as protobuf wire payloads inside WAL-mode SQLite databases linked to `conversation_summaries.db` and `jetbox_summaries_proto.pb`, beside brain artifacts and knowledge items.
- **Read-only store discipline:** OpenCode manages its own `opencode.db` schema across v1 and v2 tables; safe writes emit validated OpenCode 2.0 `SessionTransfer.Data` JSON bundles and register them through the public CLI instead of mutating private SQLite tables.
- **Mid-turn cutoffs and oversized contexts:** A session transferred during an active `/rehitch` prompt or after a rate-limit interruption ends mid-turn, and a long Antigravity session can exceed another harness's prompt budget; both require deterministic turn-boundary trimming and offline archival rather than silent truncation or paid LLM calls.

---

## Core Architectural Pillars

rehitch keeps Keel's Dependency Rule, inner layers never depending on outer ones, and four load-bearing decisions shape the package; [the map](docs/ARCHITECTURE.md) has the detail.

1. **One canonical XML provenance grammar.** Non-native events travel in `<rehitch-origin>` and `<rehitch-event>` envelopes while foreign tools adopt `rehitch__<source_harness>__<tool>` names, so multi-hop `A -> B -> C` conversions never nest wrappers or stack prefixes (see [decision 0002, Preserve non-portable events inline under one XML grammar](docs/decisions/0002-preserve-non-portable-events-inline-under-one-xml-grammar.md)).
2. **Settled turn-boundary normalization.** Unfinished trailing tool calls, dangling user prompts, and active `/rehitch` turns trim back to the last settled conversational pair with an explicit `InterruptedTurnEvent` warning (see [decision 0003, Cut transfers at the last settled turn boundary](docs/decisions/0003-cut-transfers-at-the-last-settled-turn-boundary.md)).
3. **Active-window compaction fitting.** Multi-compacted sessions whose active post-compaction slice fits a compaction-aware target pass through natively with zero archive dump, non-replay targets keep the source harness's latest LLM compaction summary, and true active-window overflow or oversized single-turn dumps archive the complete transcript to local Markdown with zero network calls (see [decision 0008, Fit active compaction windows and bound OpenCode reads per session](docs/decisions/0008-fit-active-compaction-windows-and-bound-opencode-per-session.md)).
4. **Transactional writes with read-back verification.** Every transfer writes through an atomic `FileTransactionJournal`, reads the written target back through the target adapter, verifies turn and provenance parity, and rolls back every created file and backup on failure.

---

## Project Structure

```text
rehitch/
├── src/
│   └── rehitch/                # The installable package
│       ├── core/               # Frozen RehitchConfig, namespaced logging, fault-isolated plugin discovery
│       ├── domain/             # Exceptions, port Protocols, immutable Pydantic domain schemas
│       ├── services/           # Provenance XML codec, turn-boundary trimmer, window fitter, catalog, transfer
│       ├── adapters/           # 3-OS atomic filesystem, four harness adapters, registry, SQLite catalog, skills
│       └── facade/             # Guarded RehitchEngineBuilder, RehitchEngine SDK, outbound translators, CLI
│
├── docs/                       # Technical documentation (the annotated map lives at docs/ARCHITECTURE.md)
├── edition/                    # Overlay workflow for cut public editions
├── scripts/                    # The docs audit and the edition tool
├── tests/                      # Offline test suite mirroring src/, plus linguist-generated synthetic fixtures
├── AGENTS.md                   # Agent entry point and the documentation index
├── NOTICE                      # Clean-room format reference attributions
├── STATE.md                    # Living project state
└── pyproject.toml              # PEP 621 metadata, hatchling build backend, ruff, mypy, import-linter, pytest
```

---

## Key Features

- **Sixteen local conversion routes:** Bidirectional local transfer across `claude`, `codex`, `antigravity`, and `opencode` (all 16 ordered routes including self-rewrites) with cryptographic reasoning signatures stripped on every route.
- **Lossless multi-hop chains:** Full unwrap and re-emit across all 64 two-hop chains and four-harness rings with zero wrapper nesting or prefix stacking.
- **Cross-platform path and URI codecs:** Deterministic Linux, macOS, and Windows store resolution, forward Claude project slugging, and RFC `file://` URI round-tripping with zero Unix-only stdlib imports.
- **Incremental SQLite session catalog:** Indexes session metadata by `(mtime_ns, byte_size)` without storing conversation bodies, supporting unordered multi-token search across titles, IDs, and workspace paths.
- **Managed `/rehitch` skill installer:** Installs and safely removes sentinel-guarded `SKILL.md` commands across all four harness configuration directories via `rehitch init` without overwriting unmanaged user files.
- **Guarded SDK and interactive CLI:** Synchronous `RehitchEngineBuilder` / `RehitchEngine` library surface paired with an interactive terminal session picker (`rehitch`) and scriptable `--json` subcommands.

---

## Getting Started

### 1. Local Development (Python)

Ensure you have Python 3.14+ installed. From this arrow's directory:

```bash
# Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows use: .venv\Scripts\activate

# Install the package in editable mode with its development tooling
pip install -e .
pip install --group dev

# Run the gate
pytest
ruff check . && lint-imports
mypy src tests
python scripts/audit_docs.py
```

### 2. Command-Line Usage

```bash
# Launch the interactive session picker (prioritizes the current working directory)
rehitch

# Inspect detected harnesses, CLI versions, and resolved OS store paths
rehitch providers --json

# List recent local sessions and inspect structure without printing raw bodies
rehitch list --limit 25
rehitch inspect <session-id-or-path>

# Transfer a session with full provenance and read-back verification
rehitch transfer <session-id-or-path> --to codex --exclude-current-turn --sync-memories

# Refresh and query the local SQLite metadata catalog
rehitch catalog refresh
rehitch catalog search "auth lock" --include-paths

# Install or uninstall managed /rehitch SKILL.md commands across all four harnesses
rehitch init
rehitch init --uninstall
```

Environment variable overrides for local stores:

| Variable | Overrides |
| --- | --- |
| `REHITCH_DATA_HOME` | SQLite catalog, overflow archives, and staged OpenCode bundles |
| `CLAUDE_CONFIG_DIR` | Claude Code configuration root (`~/.claude` default) |
| `CODEX_HOME` | OpenAI Codex rollout and memory root (`~/.codex` default) |
| `ANTIGRAVITY_CLI_HOME` | Google Antigravity CLI SQLite conversations directory |
| `ANTIGRAVITY_HOME` | Google Antigravity brain and knowledge directory |
| `OPENCODE_DB_PATH` | OpenCode local SQLite database file |
| `OPENCODE_CONFIG_DIR` | OpenCode configuration and skills directory |

### 3. Programmatic Usage

```python
from rehitch import RehitchEngineBuilder

engine = RehitchEngineBuilder().build()
report = engine.transfer("11111111-1111-4111-8111-111111111111", "codex", dry_run=True)
print(report.target_harness, report.resume_command)
```

### 4. Shipping a Third-Party Harness Adapter

Expose an `IHarnessAdapter` implementation (class or zero-argument factory) under the `rehitch.harnesses` entry-point group:

```toml
[project.entry-points."rehitch.harnesses"]
my_harness = "my_package.adapters:MyHarnessAdapter"
```

---

## Conventions

The project's conventions live in the rulebook, [docs/CONVENTIONS.md](docs/CONVENTIONS.md) and the documents it names. It holds the documentation system (a vendor-neutral [AGENTS.md](AGENTS.md) as the agent entry point and the single index of every document, [STATE.md](STATE.md) as the living project state, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the current map, and immutable decision records under [docs/decisions/](docs/decisions/) as the reasoning behind every settled choice), the docstring convention in its code-level section, and the rules for living documents, the rules for records and the prose law in the documents it names. Those files are normative and must not be modified; the rationale behind the system itself is recorded in the style's founding decision record, 0001.

The rulebook is owned at the style level. A project built from this template never changes it locally, and an improvement discovered while refactoring against the template is not kept as a private advantage; the project's `UPSTREAM.md` carries it back to the template as [AGENTS.md](AGENTS.md) describes, where it is verified and, if it holds, adopted for every project that follows the style.
