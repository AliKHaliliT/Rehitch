# Rehitch

An empirical engineering inquiry into lossless local session conversion across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode, paired with the [rehitch](arrows/rehitch/README.md) Python package and CLI arrow that verifies every format claim offline.

Built from [Quiver](https://github.com/AliKHaliliT/My-Styles/tree/main/Quiver), the host template of the My-Styles family. The root inquiry layer holds the aim, four numbered format and fidelity questions, the bibliography, and the immutable claim ledger, while [arrows/rehitch/](arrows/rehitch/README.md) carries the Keel-style implementation under its own gate and conventions. Local session stores across Linux, macOS, and Windows are in scope; cloud and remote stores stay outside this inquiry.

## The Philosophy: Why Does This Exist?

AI coding-session converters fail quietly when format assumptions live only in prose or pairwise translation tables. One converter silently drops reasoning summaries, subagent runs, artifacts, and model changes; another guesses reverse project slugs or overwrites private SQLite tables; and when a harness changes its wire layout, nobody can tell which route still holds.

Rehitch joins two disciplines to answer that problem. Every format hypothesis starts as a numbered question and conjecture in [docs/QUESTIONS.md](docs/QUESTIONS.md) and becomes a Supported claim in [docs/claims/](docs/claims/) only through deterministic offline runs pinned to a host commit of [arrows/rehitch/](arrows/rehitch/). Inside the arrow, a single canonical timeline and XML provenance grammar replace brittle pairwise translation tables across all sixteen source-to-target routes.

## The Domain: Lossless Cross-Harness Session Portability

Moving an in-flight coding session between Claude Code, OpenAI Codex, Google Antigravity, and OpenCode crosses four unrelated local persistence models:

- **Turn-graph reconstruction:** Claude Code links append-only JSONL records by `uuid` and `parentUuid` with compaction self-loops; Codex alternates between `legacy` and ordinal-checked `paginated` rollouts; Antigravity packs protobuf wire messages into WAL-mode SQLite steps; and OpenCode spans v1 and v2 SQLite tables with `parentID` subagents.
- **Idempotent multi-hop provenance:** Converting `A -> B -> C` without wrapper nesting or prefix stacking requires one canonical inline XML envelope (`<rehitch-origin>` and `<rehitch-event>`) and normalized `rehitch__<source_harness>__<tool>` identifiers that unwrap on every read while stripping provider reasoning signatures on every route.
- **Cross-OS workspace identity:** Linux, macOS, and Windows store paths, forward project slugs, and RFC `file://` drive-letter URIs must round-trip without Unix-only stdlib dependencies or lossy reverse-slug guessing.
- **Interrupted turns and context overflow:** Mid-turn `/rehitch` invocations, open tool calls, and oversized histories must trim to a settled conversational boundary and archive evicted middle turns offline to local Markdown before read-back verification commits the target.

## Core Architectural Pillars

Rehitch keeps Quiver's claim chain and strict jurisdiction split between the inquiry layer and the hosted arrow; [the map](docs/ARCHITECTURE.md) has the detail.

1. **The claim chain.** Four numbered questions in [docs/QUESTIONS.md](docs/QUESTIONS.md) decompose into immutable conjectures and Supported claims in [docs/claims/](docs/claims/), each quoting full measured outputs pinned to the host commit of `arrows/rehitch/` that produced them.
2. **Arrows under their own law.** The converter package lives whole under [arrows/rehitch/](arrows/rehitch/README.md) as a complete Keel arrow governed by its own `import-linter` contracts, strict `mypy`, offline `pytest`, and `arrows/rehitch/scripts/audit_docs.py` gate, linked only through [docs/arrows/rehitch.md](docs/arrows/rehitch.md).
3. **One provenance grammar, zero pairwise tables.** All sixteen ordered routes pass through one canonical domain timeline, base64url-backed `<rehitch-origin>` / `<rehitch-event>` envelopes, and prefixed foreign tool names rather than pairwise mappers.
4. **Offline deterministic verification.** Every route, two-hop chain, 3-OS codec property, overflow archive, and failed-write rollback runs offline under `pytest-socket` with zero network access and zero module monkeypatching.

## Project Structure

```text
Rehitch/
  AGENTS.md              The entry point, its commands, and the documentation index.
  STATE.md               What is in flight, queued, deferred, or blocked.
  docs/
    QUESTIONS.md         The aim, the four numbered questions, and their claims.
    ARCHITECTURE.md      The map of the inquiry and its rooms.
    BIBLIOGRAPHY.md      Every consulted specification and reference, cited by key.
    CONVENTIONS.md       The frozen documentation rulebook.
    LIVING.md            The rulebook's rules for living documents.
    RECORDS.md           The rulebook's rules for records.
    REVIEWS.md           The rulebook's rules for review records and logs.
    SOURCES.md           The rulebook's rules for the bibliography.
    PROSE.md             The prose law.
    RULES.md             The hard rules of the tree.
    CONDUCT.md           The hard rules of conduct.
    LANDING.md           The hard rules of landing.
    GATE.md              The delivery gate.
    PASSES.md            Running a review pass.
    METHOD.md            The method of a pass bound to this field.
    FOLD.md              The method of a pass, checks to record.
    ADOPTION.md          Adopting this style and re-aligning.
    REPORTING.md         The upstream report.
    EDITIONS.md          Public edition tiers and rules.
    INVARIANTS.md        What must stay true about the inquiry layer, each claim with its holder and rung.
    BASELINE.md          The repository baseline.
    UPSTREAM.md          The upstream Quiver alignment pin and open items.
    decisions/           This inquiry's own immutable decision records.
    inherited/           Quiver's decision records, carried whole and byte-identical at the pin.
    claims/              Immutable claim records holding the inquiry's verified knowledge.
    arrows/              One living manifest per arrow.
  arrows/
    rehitch/             A Keel-style Python package and CLI arrow, whole and under Keel's law.
  edition/
    overlay/             Files laid over a cut hand-made edition.
  scripts/
    audit_inquiry.py     The mechanical half of the inquiry rules, with a selftest.
    cut_edition.py       The edition tool, which cuts the tree a public repository receives.
```

## Key Features

- **Traceable empirical claims:** Every Supported claim quotes measured outputs and pins the exact host commit of `arrows/rehitch/`, verified mechanically against git history.
- **Full four-harness local coverage:** Verified across all 16 single-hop routes, all 64 two-hop chains, a four-harness ring, and 3-OS path and URI codecs.
- **Offline safety and rollback:** Transactional file writes with read-back parity verification roll back byte for byte on disagreement, and oversized sessions archive evicted middle turns locally without calling an LLM.
- **Cross-platform Python package and CLI:** Interactive session picker (`rehitch`), scriptable `--json` subcommands, incremental SQLite metadata catalog, and sentinel-guarded `/rehitch` skill installer.
- **Two-tier mechanical governance:** Independent inquiry (`scripts/audit_inquiry.py`) and package (`arrows/rehitch/scripts/audit_docs.py`) gates enforce structure, alignment, encoding, docstrings, import layers, and strict typing across Linux, macOS, and Windows CI.

## Getting Started

```bash
# Audit the inquiry layer (documents, claims, citations, pins, and alignment).
python scripts/audit_inquiry.py

# Prove the inquiry audit's own rules against planted defects.
python scripts/audit_inquiry.py --selftest

# Work the rehitch package arrow under its own law (Python 3.14+).
cd arrows/rehitch
python -m venv .venv
source .venv/bin/activate  # On Windows use: .venv\Scripts\activate
pip install -e .
pip install --group dev
pytest && ruff check . && lint-imports && mypy src tests && python scripts/audit_docs.py
```

## Conventions

The project's conventions live in the rulebook, [docs/CONVENTIONS.md](docs/CONVENTIONS.md) and the documents it names. It holds the documentation system (a vendor-neutral [AGENTS.md](AGENTS.md) as the agent entry point and the single index of every document, [STATE.md](STATE.md) as the living project state, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the current map, and immutable records under [docs/decisions/](docs/decisions/) and [docs/claims/](docs/claims/) as the reasoning and the knowledge behind every settled choice), the claim rules with their pins and figures, the pass rules and the prose law in the documents it names. Those files are normative and must not be modified; the rationale behind the system itself is recorded in the style's founding decision record, 0001.

The rulebook is owned at the style level. A project built from this template never changes it locally, and an improvement discovered while refactoring against the template is not kept as a private advantage; the project's `UPSTREAM.md` carries it back to the template as [AGENTS.md](AGENTS.md) describes, where it is verified and, if it holds, adopted for every project that follows the style.
