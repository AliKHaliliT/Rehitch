# Architecture

`rehitch` follows a hexagonal layout built inside `src/rehitch/` behind `import-linter` layer contracts. Phase 1 populates the cross-cutting core helpers, domain exception hierarchy, frozen Pydantic event and transfer schemas, port protocols, and canonical XML provenance formatter.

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
│       ├── __main__.py     # Module entry point
│       ├── py.typed        # PEP 561 typed package marker
│       ├── core/
│       │   ├── config/     # Frozen runtime configuration (RehitchConfig)
│       │   ├── logging/    # Package logger helpers without global handlers
│       │   └── plugins/    # Python entry-point discovery
│       ├── domain/
│       │   ├── exceptions/ # Domain exception hierarchy with CLI exit codes
│       │   ├── interfaces/ # Runtime-checkable port protocols
│       │   └── schemas/    # Immutable Pydantic domain models
│       └── services/
│           └── formatting/ # Base64url XML provenance codec and tool prefixing
└── tests/
    └── src/
        └── rehitch/
            ├── test_package.py
            └── services/
                └── formatting/
                    └── test_provenance_formatter.py
```

## Testing

All tests run strictly offline under `pytest-socket` (`--allow-hosts=127.0.0.1,::1 --allow-unix-socket`), deterministically randomized by `pytest-randomly`, and with zero runtime module patching or mocking. Serialization and provenance round-trips are exercised using derandomized Hypothesis property strategies.

## Exemplars

- Package door and logging hygiene: [package root](../src/rehitch/__init__.py)
- Subpackage re-export door: [events door](../src/rehitch/domain/schemas/events/__init__.py)
- Domain schema definitions: [event schemas](../src/rehitch/domain/schemas/events/event.py)
- Port protocol contract: [harness protocol](../src/rehitch/domain/interfaces/harness.py)
- Service docstring rhythm and property testing: [provenance formatter](../src/rehitch/services/formatting/provenance_formatter.py) and [provenance tests](../tests/src/rehitch/services/formatting/test_provenance_formatter.py)
