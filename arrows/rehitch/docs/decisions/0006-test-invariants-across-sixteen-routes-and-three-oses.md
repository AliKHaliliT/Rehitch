# 0006. Test stated invariants across all sixteen routes and three operating systems

Status: Accepted

Date: 2026-12-07

## Context

Every behavioral guarantee documented in `docs/INVARIANTS.md` and `docs/ARCHITECTURE.md` must rest on executable verification rather than convention alone. Across four heterogeneous AI coding harnesses (`claude`, `codex`, `antigravity`, `opencode`) and three desktop operating systems (Linux, macOS, Windows), subtle regressions in turn ordering, base64url envelope nesting, project-slug path codecs, settled-turn boundary trimming, rollback atomicity, or signature redaction could arise along a specific pairwise route, a multi-hop chain, or a platform-specific path convention.

## Decision

The `rehitch` test suite enforces stated invariants through deterministic offline fixture verification and property-based tests spanning:

- All 16 single-hop conversion routes (`4 x 4`, including self-transfers), verifying settled turn ordering, tool pairing, provenance retention, and target store read-back.
- All 16 routes under cryptographic reasoning-signature redaction and multi-hop (`4 x 4 x 4`, 64 two-hop chains plus a four-harness full ring) round-trips without duplicate XML wrapper nesting.
- Explicit POSIX (`/home/...`, `/Users/...`) and Windows (`C:\Users\...`) project-slug, URI, and default home-directory resolution codecs.
- Property-based Hypothesis generators for `<rehitch-origin>` / `<rehitch-event>` round-trips, settled-turn trimming, and facade boundary count preservation.
- Byte-for-byte backup restoration and deletion of newly created files whenever post-write verification fails.

## Consequences

- Running `.venv/bin/pytest -q` inside `arrows/rehitch` verifies the full 16-route, 64-chain, 3-OS codec, and Hypothesis invariant suite deterministically with zero network calls or module monkeypatching.
- New adapters or domain event kinds must preserve full-matrix round-trip and redaction coverage before merging to `main`.
