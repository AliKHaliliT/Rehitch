# 0011. Support agy 1.5.31 schema, WAL-safe summary upsert, and brain attachments

Status: Accepted
Date: 2026-12-15

## Context

Live end-to-end Windows validation against Claude Code 2.1.347 and Antigravity CLI (`agy`) 1.5.31 revealed three transfer failures and five parser or writer edge cases. First, `agy --conversation <id>` reported Rehitch-written sessions as not found locally because `agy` 1.5.31 requires a populated `conversation_summaries.raw_summary` protobuf BLOB, `project_id = "default-cli-project"`, `status = "CASCADE_RUN_STATUS_IDLE"`, `source = ""`, and WAL-mode per-conversation databases with `PRAGMA user_version = 1`. Second, replacing `conversation_summaries.db` as a whole file after unlinking its `-wal` and `-shm` sidecars failed on Windows with `WinError 32` whenever any `agy.exe` process kept the database open. Third, Antigravity's writer silently dropped `UserMessageEvent.attachments` and `ToolExchangeEvent.output_attachments` because Antigravity protobuf steps carry text fields alone.

## Evidence

Observed directly on Windows against `agy` 1.5.31 native throwaway conversation `8255c853-2379-4142-a650-b904cc0774f4` and Claude Code 2.1.347:

- `conversation_summaries.db` uses `PRAGMA user_version = 3`, `PRAGMA journal_mode = 'wal'`, `status = 'CASCADE_RUN_STATUS_IDLE'`, `source = ''`, `project_id = 'default-cli-project'`, `group_id = ''`, and a non-NULL `raw_summary` protobuf BLOB (`field 1` summary text, `field 2` step count, `field 3` modified Timestamp, `field 4` trajectory ID, `field 5` status `1`, `field 7` created Timestamp, `field 9` workspace message with optional git branch in `field 4`, `field 10` last user input Timestamp, `field 15` empty string, `field 16` last user input index, `field 17` trajectory metadata blob, `field 22` `4`, `field 28` `4`).
- Per-conversation `.db` files use `PRAGMA user_version = 1`, `PRAGMA journal_mode = 'wal'`, `idx` integer primary keys on `battle_mode_infos`, `executor_metadata`, `parent_references`, and `gen_metadata` (with `size`), and `trajectory_metadata_blob` carrying `field 3` UUID, `field 18 = 'default-cli-project'`, and `field 25 = 2`.
- `agy` 1.5.31 stores opaque binary thinking signatures in planner response `field 14` (645 bytes observed), which were stripped on transfer yet omitted from `opaque_signatures_stripped`.
- Claude Code 2.1.347 emitted non-`isMeta` `<command-name>/compact</command-name>` and `<local-command-stdout>` user records, indented `type:` under `metadata:` in memory YAML frontmatter, and echoed `MEMORY.md` inside `<!-- rehitch:begin source=antigravity -->` on multi-hop `--sync-memories` return transfers.

## Options considered

- Keep file-replacement writes on `conversation_summaries.db` and ask Windows users to close all `agy.exe` processes before transferring. Rejected because an active `agy` session is the most common place users invoke `/rehitch`.
- Emit plain-text attachment omission notes only in Antigravity steps without writing image files to disk. Rejected because it permanently destroys image bytes across `Claude -> Antigravity -> Claude` round-trips and prevents `agy` from inspecting attached screenshots.
- Rely on unvalidated file paths inside step markers when reading Antigravity attachments back. Rejected because an untrusted transcript could point outside the session directory and trigger arbitrary local file disclosure.

## Decision

Update the Antigravity and Claude adapters to match observed 1.5.31 and 2.1.347 stores while keeping cross-harness transfers lossless and Windows-safe.

1. Populate `conversation_summaries.raw_summary`, set `project_id = "default-cli-project"`, `status = "CASCADE_RUN_STATUS_IDLE"`, `source = ""`, WAL mode, and `PRAGMA user_version = 1` on per-conversation databases, and add `1.5.31` to `SUPPORTED_AGY_VERSIONS`.
2. Update existing `conversation_summaries.db` databases in place inside a WAL-safe `BEGIN IMMEDIATE` SQLite transaction after pre-validating `jetbox_summaries_proto.pb`, registering a row-level rollback cleanup on `ITransactionJournal` instead of unlinking `-wal` or replacing open files.
3. Materialize inline attachments under `<antigravity_home>/brain/<session_id>/attachments/` via exclusive journal writes with `[rehitch-attachment ...]` step markers, and reload them on read strictly from that confined directory while refusing symlinks and path traversal.
4. Count Antigravity planner `field 14` opaque signatures in `_decode_planner_thinking`, round-trip `git_branch` through workspace `field 4`, filter pure Claude local slash-command wrapper records, parse indented YAML frontmatter keys, deduplicate same-file or already-present `MEMORY.md` bodies across multi-hop `--sync-memories` in Claude and Codex, and inherit pre-switch or origin-chain `primary_model` when returning to Claude.

## Consequences

Transfers targeting `agy` 1.5.31 populate the exact summary protobuf and WAL headers required by `agy --conversation`, succeed concurrently on Windows while `agy.exe` is open, preserve PNG and media attachments round-trip through Antigravity brain storage, and eliminate the four Claude 2.1.347 edge cases observed in live testing. Older 19-column `agy` summary databases remain supported because the in-place upsert intersects columns against `PRAGMA table_info`.
