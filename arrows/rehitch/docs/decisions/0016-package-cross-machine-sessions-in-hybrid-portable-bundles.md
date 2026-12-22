# 0016. Package cross-machine sessions in hybrid portable bundles

Status: Accepted
Date: 2026-12-22

## Context

Users often need to move a coding session from one machine to another, either into the same harness on a second computer (`claude -> claude`, `codex -> codex`, `antigravity -> antigravity`, or `opencode -> opencode`) or into a different harness on the second machine (`A -> B`), without installing both harnesses on both hosts and without introducing a cloud service. Cross-machine transfers also cross operating systems and directory layouts, where Machine 1's workspace path (`D:\Ongoing\app`) does not exist on Machine 2 (`/Users/ali/code/app`) and where naive file copying breaks Claude project slugs, Antigravity `file://` URIs, Codex rollout `cwd` fields, and OpenCode directory pointers.

Untrusted or tampered archive files also introduce a new trust boundary. An imported `.rehitch` archive must withstand Zip-Slip path traversal (including directory entries such as `../`), symlink archive members, forged sizes or Zip-Bomb decompression expansion, bit-flipped payloads, unmanifested smuggled entries, cross-vendor cryptographic signature leakage, and credential leakage from `git remote get-url origin`.

## Options considered

- Build a hosted cloud sync service or remote storage adapter. Rejected because local-first offline execution is a permanent scope bound of this arrow, and cloud accounts add credentials, network surfaces, and hosted state.
- Export canonical timelines only and drop all raw native files. Rejected because bare same-harness moves (`A -> A`) between two machines owned by the same user would unnecessarily strip same-vendor cryptographic thinking signatures, native parent-UUID trees, and vendor-specific rollout metadata.
- Copy raw native files only with no canonical timeline. Rejected because moving `A -> B` across machines would fail whenever Machine 2 lacks an adapter or parser for Harness A's native sidecars, and because cross-vendor imports must strip opaque signatures.
- Default silently to Machine 1's foreign path or `~` when Machine 1's workspace is absent on Machine 2. Rejected because Claude Code scopes `--resume` lookup to the current directory's project slug, silently hiding unremapped sessions or polluting `~/.claude/projects/<home-slug>/memory/`.

## Decision

Introduce offline hybrid portable `.rehitch` ZIP archives behind `rehitch export` and `rehitch import` (`RehitchEngine.export_session`, `RehitchEngine.inspect_bundle`, and `RehitchEngine.import_bundle`) with three domain ports (`IBundleArchiveStore`, `INativeSessionPacker`, and `IWorkspaceResolver`):

1. Every `.rehitch` archive stores a deterministic ZIP containing `manifest.json` (schema version `1`, source OS, source workspace, sanitized git hints with embedded URL credentials scrubbed, explicit `includes_opaque_signatures` flag, and per-entry SHA-256 digests), `canonical.json` (the full canonical timeline), and optional raw `native/` files when exporting in hybrid mode (`--canonical-only` omits `native/` and guarantees zero opaque signatures inside the file).
2. `ZipBundleArchiveStore` verifies every archive member against Zip-Slip traversal (on both file and directory entries), symlink external attributes, entry-count and streaming decompressed byte caps, unmanifested extra files, and per-entry SHA-256 digests before parsing any payload.
3. On import, `BundleService` checks whether Machine 1's `source_cwd` exists on Machine 2. When absent and no `--cwd` override is provided, it refuses to write a broken foreign path and raises `WorkspaceResolutionError` carrying the source path, source OS, and sanitized git remote and branch hints (prompting interactively in a TTY or exiting cleanly in scripted mode).
4. Same-harness imports (`A -> A`) on hybrid bundles default to bare native restoration via `INativeSessionPacker` for all four harnesses, rewriting only session IDs, workspace paths, project slugs, and URIs while preserving native fidelity and verifying core conversational and workspace parity on read-back with full transactional rollback. Cross-harness imports (`A -> B`) and `--mode canonical` reuse `TransferService.transfer_loaded_session` strictly from `canonical.json`, ensuring cryptographic signatures never cross vendor boundaries.

## Consequences

Users can transfer sessions across machines and operating systems via any offline file channel (SCP, AirDrop, USB, Tailscale, or private storage) with bare native fidelity for same-harness moves and full provenance-preserving conversion for cross-harness moves. Because hybrid archives may retain same-vendor raw files when exported without `--canonical-only`, manifests expose `includes_opaque_signatures` explicitly and users sharing archives across untrusted boundaries can pass `--canonical-only` and `--no-memories`. Direct peer transport such as `rehitch send` over SSH can layer cleanly on top of this bundle format without altering the core domain or archive schema.
