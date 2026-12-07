# 0007. Re-align to Keel at f9f24a9

Status: Accepted
Date: 2026-12-07

## Context

The Keel template in `My-Styles` moved from `4cf0d0bf15681a402ad90f53e3f6bc9508d52b5d` to `f9f24a9841b5a296c237163befa5a9c940af6e33`, adding UTF-8 text validation and mechanical alignment enforcement across every seat. At the same time, inspection of this arrow against Keel's baseline and exemplars surfaced drift from the initial adoption. The README and agent guide omitted required schemas and frozen index markers, `docs/UPSTREAM.md` copied `coinwise`'s host-commit phrasing instead of pinning the template commit, `pyproject.toml` dropped style-owned configuration comments and pointed at a stale repository URL, `docs/ARCHITECTURE.md` carried history narration, public component classes omitted `Usage` blocks, return sections repeated self-describing type names, and `RehitchEngineBuilder` and plugin loading lacked runtime guards and fault isolation.

## Decision

Re-align `arrows/rehitch/` to Keel at `f9f24a9841b5a296c237163befa5a9c940af6e33`, recopying `docs/ADOPTION.md`, `docs/LIVING.md`, `docs/PROSE.md`, `scripts/audit_docs.py`, and the gained inherited records in the same change that moves `docs/UPSTREAM.md`, and bring all drifted package files under Keel's dialect.

Each record gained in `docs/inherited/` binds the tree as follows:

- [0148. Fail a tracked text file that is no UTF-8 and read past it](../inherited/0148-fail-a-tracked-text-file-that-is-no-utf-8-and-read-past-it.md) bound every tracked non-generated text file in this arrow, the prose law, the docs audit, and the invariants ledger; recopied `docs/PROSE.md` and `scripts/audit_docs.py`, added the `check_encoding` row to `docs/INVARIANTS.md`, and verified every tracked text file decodes cleanly as UTF-8.
- [0149. Hold a project to its alignment](../inherited/0149-hold-a-project-to-its-alignment.md) bound `docs/ADOPTION.md`, `docs/LIVING.md`, `docs/INVARIANTS.md`, `docs/UPSTREAM.md`, `AGENTS.md`, `scripts/audit_docs.py`, and this record; recopied the frozen documents and audit, added `check_alignment` and `check_upstream_kept` rows to `docs/INVARIANTS.md`, marked every frozen document `Frozen; do not edit.` in `AGENTS.md`, pinned `docs/UPSTREAM.md` explicitly to `f9f24a9841b5a296c237163befa5a9c940af6e33` with its required lead sentence because this arrow lives in a derived repository rather than inside `My-Styles`, and named the commit here.

In the same re-alignment pass, `README.md` was rebuilt to the ten-section baseline schema (omitting `## License` while the hosting repository is private and leaving `LICENSE` untouched as owner-only), `AGENTS.md` was rebuilt to Keel's guide and shared tail, `pyproject.toml` restored Keel's law comments and fixed `[project.urls]`, `docs/ARCHITECTURE.md` dropped history narration and aligned to the exemplar structure, `NOTICE` and `.gitattributes` shed template leftovers, public component classes gained `Usage` blocks and bare self-describing return types, `RehitchEngineBuilder` gained runtime `TypeError` guards, `HarnessRegistry` and `discover_adapter_entry_points` gained fault isolation for broken plugins, and new unit tests pin both behaviors.

## Consequences

`scripts/audit_docs.py` now enforces UTF-8 decoding, inherited-record dispositions, frozen-file integrity against the alignment commit, and the ninety-day alignment horizon for `arrows/rehitch/`. Future Keel re-alignments recopy verbatim files, move `docs/UPSTREAM.md`, and add one citing decision record in the same change.
