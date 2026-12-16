# 0014. Match Antigravity CLI compatibility by tested minor release families

Status: Accepted
Date: 2026-12-16

## Context

`AntigravityAdapter.write_session` previously matched exact patch strings (`1.1.16`, `1.4.12`, `1.5.31`) in `_SUPPORTED_VERSION_RE`. During live Windows validation, `agy` auto-updated overnight from `1.5.31` to `1.5.32` with no storage schema changes, causing default transfers targeting Antigravity to fail with `UnsupportedVersionError` until `--allow-untested-cli` was passed.

## Evidence

Observed directly on Windows when `agy` auto-updated from `1.5.31` to `1.5.32`:

- `rehitch transfer --to antigravity` rejected `1.5.32` under exact patch matching.
- Re-running with `--allow-untested-cli` wrote conversation `cffe404d-d80e-46e0-a629-ada1e80064ec.db` (including a native `step_type = 23` `CHECKPOINT` row) concurrently while `agy.exe` ran, and live `agy --conversation cffe404d-...` resumed and recalled the session cleanly (`GetConversationDetail: status: OK`).
- `OpenCodeAdapter` already guards compatibility by tested `major.minor.x` release family (`2.0.\d+`).

## Options considered

- Append each new `agy` patch release (`1.5.32`, `1.5.33`, ...) manually to an exact allowlist. Rejected because frequent `agy` patch auto-updates break every default transfer between Rehitch releases without catching schema drift.
- Remove the `agy` CLI version guard completely. Rejected because minor or major Antigravity releases can alter SQLite or protobuf schemas, as observed between `1.4.x` and `1.5.x`.

## Decision

Match tested Antigravity minor release families (`1.1.x`, `1.4.x`, `1.5.x`) using `(?<!\d)1\.(?:1|4|5)\.\d+(?!\d)` in `antigravity/adapter.py`, bringing `AntigravityAdapter` into parity with `OpenCodeAdapter`'s `2.0.\d+` family guard while keeping untested minor and major releases (`1.6.0`, `2.0.0`) blocked unless `--allow-untested-cli` is supplied.

## Consequences

Patch auto-updates within a tested Antigravity minor release series (`1.5.31`, `1.5.32`, and subsequent `1.5.x` patches) transfer smoothly without extra flags, while untested minor or major jumps still fail loudly with `UnsupportedVersionError`.
