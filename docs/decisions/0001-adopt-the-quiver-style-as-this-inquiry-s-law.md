# 0001. Adopt the Quiver style as this inquiry's law

Status: Accepted
Date: 2026-12-07

## Context

This repository investigates lossless cross-harness AI coding session conversion and hosts the `rehitch` Python implementation as a Keel arrow under `arrows/rehitch/`. An inquiry-level structure is needed to separate empirical format claims and literature provenance from package code while enforcing deterministic mechanical audits across both layers.

## Decision

Adopt `My-Styles` `Quiver` whole at commit `4cf0d0bf15681a402ad90f53e3f6bc9508d52b5d` as the governing structure of `rehitch-inquiry`.

1. **Inherited records**: All 142 template decision records (`0001` through `0142`) from `Quiver/docs/decisions/` sit unmodified inside `docs/inherited/`. Future re-alignments will cite gained inherited records individually from `docs/decisions/`.
2. **Removed demo content**: The template demonstration arrow (`arrows/coinwise/`), its manifest (`docs/arrows/coinwise.md`), demonstration claims, sample reviews (`docs/reviews/`), sample screening logs (`docs/screening/`), and demo search exports (`util_resources/searches/`) were dropped so `rehitch-inquiry` opens with its own ledger.
3. **Field bindings**: `docs/METHOD.md` binds its four `Field binding.` paragraphs to coding-assistant harness formats, open academic indexes plus vendor grey literature, relevant domain noise filters, and software-engineering evaluation checklists. `docs/BASELINE.md` and frozen rule documents remain identical to upstream `Quiver`.
4. **Hosted arrow**: `arrows/rehitch/` adopts the `Keel` template whole under [its manifest](../arrows/rehitch.md) and runs in the root CI workflow.

## Consequences

Every claim added to `docs/claims/` starts as an immutable conjecture and becomes supported only by pinning verifiable commit SHAs and reproducible outputs from `arrows/rehitch/`. Both root `scripts/audit_inquiry.py` and arrow `scripts/audit_docs.py` must stay green on every landing branch.
