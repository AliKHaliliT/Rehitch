# 0036. Replace an untouched copy and keep a backup

Status: Accepted
Date: 2026-12-26

## Context

Every transfer makes a new session. A user who goes back and forth between two harnesses is left with a row of old copies that differ by a few turns, and has to find the right one. Adding only the new turns to the earlier copy would need no removal, but it means editing a session that a harness may have open.

## Options considered

- Append the new turns to the earlier copy. Rejected because a failure halfway, or a harness that writes at the same time, damages the only copy.
- Replace every earlier copy without asking. Rejected because a user may have made two copies on purpose.
- Delete without a backup. Rejected because the check for changes covers what Rehitch reads, and a harness can store more than that.
- Keep every backup. Rejected because sessions are large and nobody would ever look through the folder.

## Decision

1. Each transfer is recorded in `moves.jsonl` in Rehitch's data folder, with a fingerprint of what the new session says when it is read back.
2. With `--replace`, the new session is written and verified first. The latest earlier copy of the same session, for the same turns and the same workspace, then goes only if its fingerprint is still the same and no program is seen to have it open. A copy that changed stays, and the report says why.
3. The earlier copy is exported as a normal bundle into `backups/` and that bundle is read back before the copy is removed.
4. A backup stays 30 days, and the newest one of each session 90. Both are settings, `backup_days` and `last_backup_days`. A transfer with `--replace` deletes the ones past their time.
5. `rehitch clean` lists the backups past their time and the overflow archives that no session, backup, or other archive names, and `--yes` deletes them. If one store cannot be searched, every archive stays. Backups are deleted only when Rehitch's own list names them.

## Consequences

Nothing is ever edited in place, so a failure leaves one copy too many and never one too few. OpenCode keeps its database open for all sessions, and Claude Code opens a transcript only while it writes, so a session that is open without a new prompt can go in OpenCode, and in a Claude Code that does not list its running sessions. The backup brings it back. A new version of Rehitch that reads a session differently finds a changed fingerprint and leaves the copy alone. An archive that only an exported bundle outside the backup folder names counts as unused. Imports are not recorded.
