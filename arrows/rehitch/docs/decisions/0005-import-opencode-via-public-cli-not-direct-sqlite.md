# 0005. Import OpenCode bundles via public CLI and never write private SQLite tables

Status: Accepted

Date: 2026-12-07

## Context

OpenCode manages its local SQLite store (`opencode.db`) with schema migrations and runtime cache invariants across releases 1.x and 2.x. Writing directly into `session`, `session_v2`, `message`, or `session_message` rows from outside the binary risks corrupting live indexes or silently bypassing OpenCode 2.0 validation.

## Decision

The `opencode` adapter reads `opencode.db` exclusively through a read-only URI (`?mode=ro`) after rejecting symbolic links and writes targets only as schema-validated OpenCode 2.0 `SessionTransfer.Data` JSON bundles. When `opencode` CLI is available and standalone bundle output is not forced, `rehitch` invokes `opencode session import <bundle> --standalone` and confirms registration via `opencode session export <id> --standalone`; otherwise it leaves the standalone bundle on disk with the exact import-and-resume command.

## Consequences

- `opencode.db` is never opened read-write or altered by `rehitch` reads or offline transfers.
- Offline testing and `--output-bundle` workflows remain deterministic without requiring an `opencode` binary on `PATH`.
- Child `parentID` subagents and legacy v1 sessions remain readable from historical `opencode.db` stores.
