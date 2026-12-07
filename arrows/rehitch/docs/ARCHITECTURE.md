# Architecture

`rehitch` follows a hexagonal layout built inside `src/rehitch/` behind `import-linter` layer contracts. Phase 7 completes the public facade SDK, translators, engine builder, CLI, and interactive session picker.

## Layout

```text
rehitch/
├── .codespellignore        # Domain and dependency spellings outside standard dictionaries
├── .editorconfig           # Line endings and indentation shared across editors
├── .gitattributes          # End-of-line policy and generated fixture exclusions
├── .gitignore              # Ignored caches, virtual environments, and build outputs
├── .github/
│   └── workflows/
│       └── ci.yml          # Standalone package workflow used outside the host inquiry
├── AGENTS.md               # Entry point, verification commands, and index
├── LICENSE                 # MIT License
├── NOTICE                  # Clean-room format reference attributions
├── pyproject.toml          # Build configuration, Ruff, Mypy, Pytest, and Import Linter rules
├── README.md               # Package overview and commands
├── STATE.md                # Living state register
├── docs/
│   ├── ADOPTION.md         # Frozen template adoption law
│   ├── ARCHITECTURE.md     # This architecture map and exemplar guide
│   ├── BASELINE.md         # Required baseline inventory and triggers
│   ├── CONDUCT.md          # Frozen engineering conduct rules
│   ├── CONVENTIONS.md      # Frozen document species rules
│   ├── EDITIONS.md         # Frozen edition cutting rules
│   ├── GATE.md             # Frozen CI verification rules
│   ├── INVARIANTS.md       # Mechanical and reviewable guarantees
│   ├── LANDING.md          # Frozen landing discipline
│   ├── LIVING.md           # Frozen living document constraints
│   ├── PROSE.md            # Frozen prose style law
│   ├── RECORDS.md          # Frozen record immutability law
│   ├── REPORTING.md        # Frozen audit reporting law
│   ├── RULES.md            # Frozen rulebook for code and tests
│   ├── UPSTREAM.md         # Upstream `Keel` alignment pin
│   ├── decisions/          # Project architectural decision records
│   └── inherited/          # Frozen `Keel` decision records `0001` through `0147`
├── edition/
│   └── overlay/            # Overlay files applied when cutting the standalone edition
├── scripts/
│   ├── audit_docs.py       # Mechanical documentation and docstring auditor
│   └── cut_edition.py      # Standalone edition exporter
├── src/
│   └── rehitch/
│       ├── __init__.py     # Public package door attaching NullHandler, version, and facade SDK exports
│       ├── __main__.py     # Module entry point delegating to facade CLI
│       ├── py.typed        # PEP 561 typed package marker
│       ├── core/
│       │   ├── config/     # Frozen runtime configuration (RehitchConfig)
│       │   ├── logging/    # Package logger helpers without global handlers
│       │   └── plugins/    # Python entry-point discovery
│       ├── domain/
│       │   ├── exceptions/ # Domain exception hierarchy with CLI exit codes
│       │   ├── interfaces/ # Runtime-checkable port protocols
│       │   └── schemas/    # Immutable Pydantic domain models
│       ├── services/
│       │   ├── catalog/    # Catalog refresh and metadata query service
│       │   ├── formatting/ # Base64url XML provenance codec and tool prefixing
│       │   ├── normalization/ # Turn-boundary trimmer and offline window fitter
│       │   └── transfer/   # Atomic transfer pipeline and parity verifier
│       ├── adapters/
│       │   ├── catalog/    # Incremental SQLite session metadata index without message bodies
│       │   ├── filesystem/ # 3-OS path resolution, atomic transaction journal, bounded JSONL
│       │   ├── harnesses/
│       │   │   ├── antigravity/ # Antigravity protobuf wire codec, SQLite WAL reader/installer, brain & knowledge IO
│       │   │   ├── claude/ # Claude Code graph walker, subagent, todo/plan, memory, reader/writer
│       │   │   ├── codex/  # OpenAI Codex dual-mode rollout reader, subagent, memory, writer
│       │   │   └── opencode/ # OpenCode read-only SQLite reader, v2 bundle codec, and CLI bridge
│       │   ├── registry/   # Harness adapter registry and plugin wiring
│       │   └── skills/     # Managed /rehitch SKILL.md multi-harness installer
│       └── facade/
│           ├── cli/        # Argument parser, questionary picker, text/JSON presenter, CLI entry point
│           ├── engine/     # Fluent RehitchEngineBuilder and synchronous RehitchEngine SDK
│           ├── schemas/    # Immutable public report models
│           └── translators/ # Pure domain-to-facade boundary translators
└── tests/
    ├── fixtures/           # Synthetic linguist-generated transcripts for offline test suites
    └── src/
        └── rehitch/
            ├── test_package.py
            ├── adapters/
            │   ├── catalog/
            │   │   └── test_sqlite_catalog.py
            │   ├── filesystem/
            │   │   ├── test_atomic_fs.py
            │   │   ├── test_jsonl_io.py
            │   │   └── test_os_paths.py
            │   ├── harnesses/
            │   │   ├── antigravity/
            │   │   │   └── test_antigravity_adapter.py
            │   │   ├── claude/
            │   │   │   └── test_claude_adapter.py
            │   │   ├── codex/
            │   │   │   └── test_codex_adapter.py
            │   │   └── opencode/
            │   │       └── test_opencode_adapter.py
            │   ├── registry/
            │   │   └── test_harness_registry.py
            │   └── skills/
            │       └── test_rehitch_installer.py
            ├── facade/
            │   ├── cli/
            │   │   └── test_cli.py
            │   ├── engine/
            │   │   └── test_engine.py
            │   └── translators/
            │       └── test_domain_to_facade.py
            └── services/
                ├── catalog/
                │   └── test_catalog_service.py
                ├── formatting/
                │   └── test_provenance_formatter.py
                ├── normalization/
                │   ├── test_turn_boundary.py
                │   └── test_window_fitter.py
                └── transfer/
                    └── test_transfer_service.py
```

## Testing

All tests run strictly offline under `pytest-socket` (`--allow-hosts=127.0.0.1,::1 --allow-unix-socket`), deterministically randomized by `pytest-randomly`, and with zero runtime module patching or mocking. Adapter suites copy `tests/fixtures/` into `tmp_path` to exercise full bidirectional filesystem and transfer behavior safely.

## Exemplars

- Package door and logging hygiene: [package root](../src/rehitch/__init__.py)
- Domain schema definitions: [event schemas](../src/rehitch/domain/schemas/events/event.py)
- Service docstring rhythm and orchestrator: [transfer service](../src/rehitch/services/transfer/transfer_service.py)
- Harness adapter architecture: [Claude adapter](../src/rehitch/adapters/harnesses/claude/adapter.py), [Codex adapter](../src/rehitch/adapters/harnesses/codex/adapter.py), [Antigravity adapter](../src/rehitch/adapters/harnesses/antigravity/adapter.py), and [OpenCode adapter](../src/rehitch/adapters/harnesses/opencode/adapter.py)
- Public facade composer and CLI: [engine builder](../src/rehitch/facade/engine/builder.py) and [CLI entrypoint](../src/rehitch/facade/cli/cli.py)
