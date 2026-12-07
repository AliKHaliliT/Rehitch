# 0002. Re-align to Quiver at f9f24a9 and replace broken claim pins

Status: Accepted
Date: 2026-12-07

## Context

The Quiver template in `My-Styles` moved from `4cf0d0bf15681a402ad90f53e3f6bc9508d52b5d` to `f9f24a9841b5a296c237163befa5a9c940af6e33`, adding UTF-8 text validation and mechanical alignment enforcement across every seat. Two additional defects broke CI on `main`. First, rewriting commit author emails before pushing changed the arrow verification commit from `6a5460bd89a9f52cb58312d6bd45ca2ebe1a28f9` to `46ecefe99b4fb049c9d0d919ca135c9c78c4647e`, leaving committed claims `0005` through `0008` pinning a commit absent from git history so `check_pins` failed even under supersession while `check_record_immutability` forbade editing them in place. Second, the `rehitch` job in `.github/workflows/ci.yml` invoked `python -m build` without installing `build`. In addition, the root `README.md`, `AGENTS.md`, `docs/ARCHITECTURE.md`, `docs/INVARIANTS.md`, `docs/UPSTREAM.md`, `.gitattributes`, `.codespellignore`, and `edition/withheld.txt` drifted from Quiver's baseline and exemplars.

## Options considered

- Amend tip commit `e5c571c` in place to rewrite `6a5460bd89a9f52cb58312d6bd45ca2ebe1a28f9` to `46ecefe99b4fb049c9d0d919ca135c9c78c4647e` and force-push `main`. Refused by the owner in favor of a forward-only fix on a feature branch.
- Supersede `0005` through `0008` while keeping them in `docs/claims/`. Impossible under `scripts/audit_inquiry.py`, because `check_pins` validates every pin on every claim file regardless of status.
- Remove broken pre-rewrite claims `0005` through `0008` forward-only (leaving their historical copies at `e5c571c`), write fresh verified claims `0009` through `0012` pinned to the re-aligned arrow commit `395a0ffd4b8bb69a1015b980b33e4a8ef6bd41fa`, and update the `Status:` lines of conjectures `0001` through `0004` to `Superseded by 0009` through `0012`. Chosen with explicit owner approval.

## Decision

Re-align this inquiry to Quiver at `f9f24a9841b5a296c237163befa5a9c940af6e33`, recopying `docs/ADOPTION.md`, `docs/LIVING.md`, `docs/PROSE.md`, `scripts/audit_inquiry.py`, and the gained inherited records in the same change that moves `docs/UPSTREAM.md`, replace the broken pre-rewrite claims forward-only, and fix the CI packaging step.

Each record gained in `docs/inherited/` binds the tree as follows:

- [0143. Fail a tracked text file that is no UTF-8 and read past it](../inherited/0143-fail-a-tracked-text-file-that-is-no-utf-8-and-read-past-it.md) bound every tracked non-generated text file outside `arrows/`, the prose law, the inquiry audit, and the invariants ledger; recopied `docs/PROSE.md` and `scripts/audit_inquiry.py`, added the `check_encoding` row to `docs/INVARIANTS.md`, and verified every tracked inquiry file decodes cleanly as UTF-8.
- [0144. Hold a project to its alignment](../inherited/0144-hold-a-project-to-its-alignment.md) bound `docs/ADOPTION.md`, `docs/LIVING.md`, `docs/INVARIANTS.md`, `docs/UPSTREAM.md`, `AGENTS.md`, `scripts/audit_inquiry.py`, and this record; recopied the frozen documents and audit, added `check_alignment` and `check_upstream_kept` rows to `docs/INVARIANTS.md`, marked every frozen document `Frozen; do not edit.` in `AGENTS.md`, moved `docs/UPSTREAM.md` to `f9f24a9841b5a296c237163befa5a9c940af6e33` with its required lead sentence, and named the commit here.

In the same pass, root `README.md` was rebuilt to Quiver's baseline schema (omitting `## License` while the repository is private and leaving `arrows/rehitch/LICENSE` untouched as owner-only), `AGENTS.md` restored the two-column index and shared tail, `docs/ARCHITECTURE.md` and `docs/INVARIANTS.md` aligned to Quiver's exemplars, `.github/workflows/ci.yml` added `python -m pip install build` to the `Package` step and the advisory `codespell` dependency audit to `inquiry`, unused demo leftovers (`edition/withheld.txt`, `util_resources/searches/**` in `.gitattributes`, and demo author terms in `.codespellignore`) were removed, broken pre-rewrite claims `0005` through `0008` were removed forward-only, conjectures `0001` through `0004` moved their `Status:` lines to `Superseded by 0009` through `0012`, and fresh verified claims `0009` through `0012` pinned `arrows/rehitch at 395a0ffd4b8bb69a1015b980b33e4a8ef6bd41fa`.

## Consequences

Both `scripts/audit_inquiry.py` and the `rehitch` packaging job pass without rewriting `main`, every current claim resolves against git history with zero stale-pin advisories, and `scripts/audit_inquiry.py` holds this inquiry to its UTF-8, frozen-file, disposition, and ninety-day alignment rules from this commit onward.
