# 0001. Adopt the Keel style whole as this arrow's law

Status: Accepted
Date: 2026-12-07

## Context

`rehitch` sits inside `rehitch-inquiry` under `arrows/rehitch/` as an experimental Python package and CLI tool converting local sessions across Claude Code, Codex, Antigravity, and OpenCode. It needs a modular Python layout, enforceable import boundaries, uniform docstring structure, and cross-platform packaging rules aligned with its host inquiry.

## Decision

Adopt `My-Styles` `Keel` whole as the structure and rulebook for `arrows/rehitch/`.

1. **Inherited decisions**: All 147 template decision records (`0001` through `0147`) from `Keel/docs/decisions/` sit unmodified inside `docs/inherited/`. Future re-alignments cite new inherited records explicitly from `docs/decisions/`.
2. **Demo removal and skeleton**: The `keel` sample code (`src/keel/`), sample tests (`tests/src/keel/`), sample fixtures, and `scripts/record_gemini_fixture.py` were removed cleanly and replaced by the initial `src/rehitch/` skeleton and offline package hygiene tests.
3. **Tool configuration and stack bindings**: `pyproject.toml` retains all unmarked `Keel` lint, complexity, docstring, and import-graph laws while binding runtime dependencies (`pydantic>=2`, `questionary>=2.0`), package scripts, and stack-specific `mypy` and `import-linter` clauses marked with `# Stack binding`.
4. **Root additions**: Clean-room specification acknowledgments live in `NOTICE` and package-specific domain words live in `.codespellignore`, both registered in `docs/ARCHITECTURE.md`.

## Consequences

Every subsequent module added under `src/rehitch/` must honor folder purity, door-only subpackage `__init__.py` exports, NumPy docstring rhythm without module docstrings, and `import-linter` directionality before any feature branch may land on `main`.
