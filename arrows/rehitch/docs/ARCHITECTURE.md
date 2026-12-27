# Architecture

This arrow follows Keel's Hexagonal Architecture (Ports and Adapters) shape and enforces Clean Architecture's Dependency Rule with import-linter; the reasoning behind the shape lives in the inherited decision records, [0004. Describe the architecture as Hexagonal rather than DDD](inherited/0004-describe-the-architecture-as-hexagonal.md) for the naming and [0005. Translate only outward at the facade boundary](inherited/0005-translate-only-outward-at-the-facade-boundary.md) for the boundary. The domain holds frozen Pydantic session schemas, typed exceptions, and runtime-checkable port protocols; services implement canonical provenance formatting, settled turn-boundary trimming, offline window fitting, catalog orchestration, and transactional transfer verification; adapters implement cross-platform filesystem journals, four bidirectional harness codecs, the adapter registry, the SQLite catalog, and the skill installer; and the facade composes everything through a guarded builder, outbound report translators, and a cross-platform CLI.

Two layout conventions hold throughout, as in Keel. Every directory contains either subpackages or modules, never a mix, with the package root as the sole exception, and an `__init__.py` appears only where it re-exports, so the grouping directories are bare namespace packages.

```text
rehitch/
├── .codespellignore            # Project domain terms outside standard dictionaries
├── .editorconfig               # Line endings and indentation shared across editors
├── .gitattributes              # End-of-line policy and generated fixture exclusions
├── .gitignore                  # Ignored caches, virtual environments, worktrees, and build outputs
├── .github/
│   └── workflows/
│       └── ci.yml              # Standalone package workflow carried inertly inside the host inquiry
├── AGENTS.md                   # Agent entry point and the single documentation index
├── CHANGELOG.md                # What each release brings its users
├── NOTICE                      # Clean-room format reference attributions
├── pyproject.toml              # PEP 621 metadata, build backend, ruff, mypy, import-linter, pytest
├── README.md                   # Package overview, philosophy, and setup guide
├── STATE.md                    # Living project state (Now / Next / Deferred / Blocked)
│
├── docs/                       # Technical documentation (indexed in AGENTS.md)
│   ├── ADOPTION.md             # Template adoption and re-alignment law (frozen; do not edit)
│   ├── ARCHITECTURE.md         # This file; the annotated map of the arrow
│   ├── BASELINE.md             # The repository baseline (always-present files and their rules)
│   ├── CONDUCT.md              # Engineering conduct rules (frozen; do not edit)
│   ├── CONVENTIONS.md          # The documentation rulebook (frozen; do not edit)
│   ├── EDITIONS.md             # Public edition cutting rules (frozen; do not edit)
│   ├── GATE.md                 # Delivery gate checklist (frozen; do not edit)
│   ├── INVARIANTS.md           # What must stay true about the arrow, each claim with its holder and rung
│   ├── LANDING.md              # Branch landing discipline (frozen; do not edit)
│   ├── LIVE-VALIDATION.md      # Harness-agnostic, OS-adaptive live validation prompt suite
│   ├── LIVING.md               # The rulebook's rules for living documents (frozen; do not edit)
│   ├── PROSE.md                # The prose law (frozen; do not edit)
│   ├── RECORDS.md              # The rulebook's rules for records (frozen; do not edit)
│   ├── RELEASING.md            # How a version reaches its users, and what the owner sets up once
│   ├── REPORTING.md            # The upstream report specification (frozen; do not edit)
│   ├── RULES.md                # The hard rules of the tree (frozen; do not edit)
│   ├── UPSTREAM.md             # Upstream Keel alignment pin and open items
│   ├── decisions/              # This arrow's own immutable decision records
│   └── inherited/              # Keel's decision records, carried whole and byte-identical at the pin
│
├── edition/                    # What the package's public editions need of their own (docs/EDITIONS.md)
│   └── overlay/                # Files laid over the hand-made edition, the plain workflow first
│
├── packaging/                  # The standalone program's entry point and the installers of a release
│
├── scripts/
│   ├── audit_docs.py           # The Docs command; checks living documents, docstrings, layout, and alignment
│   ├── build_standalone.py     # Builds the standalone program for the system it runs on
│   └── cut_edition.py          # The edition tool; cuts the tree a public repository receives
│
├── src/                        # The src layout; prevents importing the uninstalled tree
│   └── rehitch/                # The installable package
│       ├── __init__.py         # Curated public surface attaching NullHandler and facade exports
│       ├── __main__.py         # Module entry point delegating to the facade CLI
│       ├── py.typed            # PEP 561 marker; ships the package as typed
│       │
│       ├── core/               # Package-wide infrastructure
│       │   ├── config/         # Frozen RehitchConfig bounds and token budgets, and the user's settings file
│       │   ├── json_text/      # The one reader of JSON that Rehitch did not write
│       │   ├── logging/        # Namespaced logger helpers without global handlers
│       │   ├── paths/          # Text-only tests for a path that is absolute or leaves the local disk
│       │   ├── plugins/        # Fault-isolated entry-point discovery
│       │   ├── version/        # The one place that names the version
│       │   └── visible_text/   # Escapes in the place of characters that hide text or steer a terminal
│       │
│       ├── domain/             # Absolute source of truth (no IO frameworks)
│       │   ├── exceptions/     # Typed domain exception hierarchy with deterministic CLI exit codes
│       │   ├── interfaces/     # Runtime-checkable port Protocols (harnesses, catalog, bundles, skills, upkeep)
│       │   └── schemas/        # Immutable Pydantic domain models (events, sessions, transfers, bundles, upkeep) and their text types
│       │
│       ├── services/           # Business logic orchestration
│       │   ├── bundles/        # Cross-machine portable `.rehitch` export, inspection, and import orchestration
│       │   ├── catalog/        # Metadata refresh and query orchestration
│       │   ├── formatting/     # Base64url XML provenance codec, cross-harness tool prefixing, titles, and timestamps
│       │   ├── normalization/  # Settled turn-boundary trimmer, turn range, attached-file carrier, offline token estimator, and window fitter
│       │   ├── redaction/      # Finder of secrets in what an export is about to write
│       │   ├── trajectories/   # Writer of ATIF documents for evaluation and training tools
│       │   ├── transcripts/    # Writer of a session as Markdown for people and chats
│       │   ├── transfer/       # Atomic transfer pipeline, read-back parity verifier, and session fingerprint
│       │   └── upkeep/         # Record of transfers, replacement of untouched copies, and cleanup of backups and archives
│       │
│       ├── adapters/           # Concrete IO and harness implementations
│       │   ├── bundles/        # Verified ZIP archive store, git/workspace resolver, 4 native packers, and the child conversations of an Antigravity session
│       │   ├── catalog/        # Incremental SQLite metadata store without message bodies
│       │   ├── filesystem/     # 3-OS path resolution, safe file names, paths mentioned in notes, managed sections of memory files, program lookup, files another program has open, text search, atomic transaction journal, bounded JSONL IO
│       │   ├── harnesses/
│       │   │   ├── antigravity/ # Protobuf wire codec, SQLite WAL reader/installer, brain and knowledge IO
│       │   │   ├── claude/     # UUID graph walker, subagent, task-list/plan, memory, reader and writer
│       │   │   ├── codex/      # Dual-mode rollout reader, subagent, memory, and writer
│       │   │   └── opencode/   # Read-only SQLite reader, stored files, v2 bundle codec, and CLI bridge
│       │   ├── registry/       # Harness adapter registry and fault-isolated plugin loader
│       │   ├── skills/         # Sentinel-guarded `/rehitch` `SKILL.md` multi-harness installer
│       │   └── upkeep/         # Lists of transfers and backups in Rehitch's data folder
│       │
│       └── facade/             # Public surface: what an embedding caller or CLI user touches
│           ├── cli/            # Argument parser, questionary picker, presenter, plain-text output, and CLI entry point
│           ├── engine/         # Guarded RehitchEngineBuilder and synchronous RehitchEngine SDK
│           ├── schemas/        # Immutable public report models
│           └── translators/    # Pure domain-to-facade boundary translators (outbound only)
│
└── tests/                      # Automated test suite mirroring src/
    ├── fixtures/               # Synthetic linguist-generated harness transcripts for offline suites
    └── src/rehitch/            # One suite per unit at its mirrored path, plus test_package.py
```

## Testing

Suites live in `tests/`, mirroring the source tree, one suite named after the unit it covers. A collaborator is replaced only at an architectural seam, by a hand-written fake satisfying the port in `domain/interfaces` that it stands in for, never by patching a module's internals, since a test bound to an implementation voids the substitutability the ports exist to provide. No coverage threshold is imposed, so breadth stays a judgment call while placement and substitution do not. A test is proved by the failure it catches, named before it is written, watched failing against a mutation after, and watched failing again when the fix it guards is reverted (see [Keel's decision 0059. Prove a test by the failure it catches](inherited/0059-prove-a-test-by-the-failure-it-catches.md)). No request leaves the loopback, the test configuration refusing one and a test that must reach a host naming it in the open (see [Keel's decision 0071. Refuse every connection that leaves the loopback in a suite](inherited/0071-refuse-every-connection-that-leaves-the-loopback-in-a-suite.md)).

The provenance, normalization, path-codec, and facade-translator suites carry the property shape (see [Keel's decision 0035. Test stated invariants with derandomized properties](inherited/0035-test-stated-invariants-with-derandomized-properties.md)). Every property runs derandomized with no example database so the pinned tree reproduces the same result on every run, and adapter suites copy `tests/fixtures/` into `tmp_path` to exercise full bidirectional filesystem and transfer behavior offline.

## Exemplars

The map says where things live; these files say how they read. An artifact of a kind listed here is cut from its exemplar and rewritten, never written fresh from the rule, because the rule names what must exist and only these bytes carry the dialect.

- Package door and logging hygiene: `src/rehitch/__init__.py`.
- Guarded fluent builder and public facade: `src/rehitch/facade/engine/builder.py` and `src/rehitch/facade/engine/engine.py`.
- Outbound boundary translators: `src/rehitch/facade/translators/domain_to_facade.py`.
- Service orchestration and docstring rhythm: `src/rehitch/services/transfer/transfer_service.py`.
- Bidirectional harness adapter: `src/rehitch/adapters/harnesses/claude/adapter.py`.
- Suite combining examples and derandomized properties: `tests/src/rehitch/services/formatting/test_provenance_formatter.py`.
- Upstream alignment file: `docs/UPSTREAM.md`.
- Decision record in Keel's dialect: `docs/inherited/0035-test-stated-invariants-with-derandomized-properties.md`.
