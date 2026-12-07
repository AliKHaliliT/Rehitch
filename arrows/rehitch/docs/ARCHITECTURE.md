# Architecture

`rehitch` follows a hexagonal layout built inside `src/rehitch/` behind `import-linter` layer contracts. Phase 0 establishes the package shell, documentation ledger, build metadata, and platform-agnostic import guard while domain, service, adapter, and facade modules arrive across ordered feature branches.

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
│       ├── __init__.py     # Public package door attaching NullHandler and version
│       ├── __main__.py     # Module entry point executed cleanly under python -m rehitch
│       └── py.typed        # PEP 561 typed package marker
└── tests/
    └── src/
        └── rehitch/
            └── test_package.py  # Import hygiene, NullHandler, version, and AST OS checks
```

## Testing

All tests run strictly offline under `pytest-socket` (`--allow-hosts=127.0.0.1,::1 --allow-unix-socket`), deterministically randomized by `pytest-randomly`, and with zero runtime module patching or mocking. Platform-specific path logic is exercised through explicit environment-mapping injection so Linux, macOS, and Windows branches run cleanly on any machine.

## Exemplars

- Package door and logging hygiene: [package root](../src/rehitch/__init__.py)
- Command entry point docstring rhythm: [module main](../src/rehitch/__main__.py)
- Offline package and AST tests: [package tests](../tests/src/rehitch/test_package.py)
