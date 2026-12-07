# Agent orientation

The `rehitch` package converts local AI coding-assistant sessions across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode while keeping chronological provenance, subagents, artifacts, and memories intact.

Every architectural layer sits under `src/rehitch/` behind enforced `import-linter` contracts.

## Verify

Run all five commands inside `arrows/rehitch/` before landing a branch on `main`:

1. `python scripts/audit_docs.py --selftest && python scripts/cut_edition.py --selftest && python scripts/audit_docs.py`
2. `ruff check . && lint-imports`
3. `ruff check --select S105,S106 .`
4. `mypy src tests`
5. `pytest`

## Documentation index

| Document | Species | Purpose |
|---|---|---|
| [README](README.md) | overview | Package summary, installation, and CLI usage |
| [STATE](STATE.md) | register | Living log of current and queued tasks |
| [ARCHITECTURE](docs/ARCHITECTURE.md) | map | Module map, test contract, and exemplars |
| [INVARIANTS](docs/INVARIANTS.md) | register | Mechanical and reviewable guarantees |
| [UPSTREAM](docs/UPSTREAM.md) | register | Alignment pin against `Keel` and open upstream entries |
| [ADOPTION](docs/ADOPTION.md) | rule | Template adoption and re-alignment law |
| [BASELINE](docs/BASELINE.md) | rule | Required baseline files and trigger table |
| [CONDUCT](docs/CONDUCT.md) | rule | Engineering verification discipline |
| [CONVENTIONS](docs/CONVENTIONS.md) | rule | Document species rules and prose discipline |
| [EDITIONS](docs/EDITIONS.md) | rule | Standalone edition cutting rules |
| [GATE](docs/GATE.md) | rule | CI workflow gate specification |
| [LANDING](docs/LANDING.md) | rule | Branch cleanup and merge rules |
| [LIVING](docs/LIVING.md) | rule | Living document constraints |
| [PROSE](docs/PROSE.md) | rule | Style, spelling, and prose hygiene rules |
| [RECORDS](docs/RECORDS.md) | rule | Record immutability law |
| [REPORTING](docs/REPORTING.md) | rule | Gate and check reporting rules |
| [RULES](docs/RULES.md) | rule | Source, docstring, and test verification law |
| [0001. Adopt the Keel style whole as this arrow's law](docs/decisions/0001-adopt-the-keel-style-whole-as-this-arrow-s-law.md) | record | Initial adoption of the `Keel` template |
| [0002. Preserve non-portable events inline under one XML grammar](docs/decisions/0002-preserve-non-portable-events-inline-under-one-xml-grammar.md) | record | Base64url XML provenance envelope and tool-prefix design |
| [0003. Cut transfers at the last settled turn boundary](docs/decisions/0003-cut-transfers-at-the-last-settled-turn-boundary.md) | record | Settled-turn cutoff and incomplete tool trimming |
| [0004. Archive overflow turns offline instead of LLM summary](docs/decisions/0004-archive-overflow-turns-offline-instead-of-llm-summary.md) | record | Offline token fitting and Markdown overflow archival |
| [0005. Import OpenCode bundles via public CLI and never write private SQLite tables](docs/decisions/0005-import-opencode-via-public-cli-not-direct-sqlite.md) | record | Read-only OpenCode SQLite and CLI bundle imports |
| [0006. Test stated invariants across all sixteen routes and three operating systems](docs/decisions/0006-test-invariants-across-sixteen-routes-and-three-oses.md) | record | Cross-route matrix, chain, and OS codec verification law |
| [inherited decisions](docs/inherited/) | record | Frozen upstream `Keel` decision records `0001` through `0147` |
