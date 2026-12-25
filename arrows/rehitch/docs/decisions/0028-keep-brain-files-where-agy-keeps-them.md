# 0028. Keep brain files where agy keeps them

Status: Accepted
Date: 2026-12-25

## Context

A conversation of Antigravity has a brain folder with its plan, checklist, uploads, and other files. rehitch read and wrote it under `~/.gemini/antigravity`, the root of the desktop editor. [0011. Support agy 1.5.31 schema, WAL-safe summary upsert, and brain attachments](0011-support-agy-1-5-31-wal-upsert-and-brain-attachments.md) put attachments there too. Conversations of the command-line tool are stored under `~/.gemini/antigravity-cli`.

## Evidence

A live test of `ebd65b9` with agy 1.6.2 on Windows looked for the brain folders of a conversation and of its subagent. Both had one under `antigravity-cli/brain` and none under `antigravity/brain`. The same holds for two older test conversations, whose folders also hold `.user_uploaded`. No plan was among the files, so where `agy` puts one follows from the folder and was not seen.

## Options considered

- Read and write the folder of the command-line tool alone. Rejected because earlier transfers left attachments and memories in the other one, and a session would lose its images.
- Write into both folders. Rejected because two copies drift apart as soon as one is edited.

## Decision

1. Both folders are read. Where both hold a file of the same name, the one of `agy` counts.
2. Every new file goes under `antigravity-cli/brain`.
3. `--preserve-id` is refused when either folder holds files for the ID.

## Consequences

Plans, checklists, and uploads from `agy` now travel. So does anything else an agent left in its brain folder, which can make a bundle larger. Knowledge items are still read from the root of the desktop editor.
