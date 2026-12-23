# 0017. Refuse unsafe IDs, names, and network paths from a bundle

Status: Accepted
Date: 2026-12-23

## Context

An import must withstand a hostile archive, as [0016. Package cross-machine sessions in hybrid portable bundles](0016-package-cross-machine-sessions-in-hybrid-portable-bundles.md) says, and the checks that record added cover the names of the ZIP members. Other values in the archive still reached a path, a command, or the network unchecked.

The adversary is whoever wrote the bundle or last held the file. That person sets every byte of it, the digests included, and wants the importing machine to write outside the harness stores, run a command, or connect to a host of their choice. Nothing here withstands someone who can already run code on the importing machine.

## Evidence

Bundles forged from valid exports, with every digest recomputed, were imported on Windows at `ade4c8b` into throwaway stores. Every network path named `localhost`. The last two rows come from planting a path in each string of the fixture bundles, and in fields the fixtures lack, one at a time over 5,407 imports, with every filesystem call on a planted network path recorded and stopped.

| Value in the bundle | What the import did with it |
| --- | --- |
| `source_session_id` `../../../escape` under `--preserve-id` | Antigravity reported a verified import and left `escape.db` outside its store, and OpenCode did the same for `ses_/../../../escape`. |
| `source_session_id` `x && echo INJECTED` under `--preserve-id` | The resume command became `agy --conversation x && echo INJECTED`, which `--launch` runs as two commands. |
| `C:evil.json` as a `relpath`, or as the last segment of a member path that has no `relpath` | The Claude packer accepted it, and Windows joins such a name to the current folder of that drive when the store is on another one. |
| `source_cwd` as `\\localhost\...`, `//localhost/...`, or `\??\UNC\localhost\...` | Windows asked the host in all three spellings, before any prompt. |
| `sessionId` or a plan path in a Claude transcript, or `source_path` of a memory under `--sync-memories` | A filesystem call received the network path it held. |
| A trigger or a view inside a bundled Antigravity database | It gave the conversation ID another value after the import had rewritten it, and the read-back passed that value to a filesystem call. |

On the changed code the same 5,407 imports passed no planted network path to a filesystem call and wrote nothing outside the stores.

## Options considered

- Sanitize an unsafe ID or name and continue. Rejected because the user never learns that the bundle was hostile or damaged, and two different names can become one.
- Mint a fresh ID when the bundle's own cannot be kept, as the Claude and OpenCode packers did. Rejected because `--preserve-id` is an explicit request, and ignoring it hides the problem.
- Trust the SHA-256 digests. Rejected because they sit in the archive they describe, so whoever edits a value also updates its digest. They detect corruption, not authorship.
- Refuse network paths in `IWorkspaceResolver.directory_exists`. Rejected because the same call serves a user's own `--cwd \\server\share`, which must keep working.

## Decision

1. Under `--preserve-id` an ID is kept only in the form the target harness gives its own, a version 4 UUID for Claude, any UUID for Codex and Antigravity, and `ses_` followed by letters, digits, `_`, or `-` for OpenCode. Any other raises `CorruptSessionError` before a file is written, and a dry run raises it too. Without the flag the ID is only provenance, and an unusual one still imports.
2. One definition says what a safe file name is. It refuses an empty name, `.`, `..`, a separator, a colon, a null byte, and a character UTF-8 cannot store. The archive store holds member paths and `relpath` to it on read and on write. An export leaves behind a sidecar that fails it and records no name for such a primary file. A subagent file that fails it makes the export canonical, because a native import without that run would fail its own read-back.
3. One function in `core/paths` decides from the text alone whether Windows would leave the local disk to open a path. An import refuses a network `source_cwd` and asks for `--cwd`, path comparison treats a network path as text, and a network plan path from a transcript is opened only inside the user's own plans folder.
4. An ID read from a transcript or a database is joined to a path only when it is a safe file name.

## Consequences

A workspace that really lives on a share, `\\wsl.localhost` included, has to be named with `--cwd` at each import. A bundle that an earlier version wrote with a colon in a file name is refused, and exporting the session again leaves that file behind.

No path counts as a network path on Linux or macOS, so an automounter that turns `/net/<host>` into a mount is not covered. A name that Windows cannot store for another reason, such as one with a question mark, still stops an import there with the error of the operating system, and the import rolls back. A Claude memory or task list whose name is not valid UTF-8 still fails an export, as it fails a transfer, because the canonical timeline records that name.
