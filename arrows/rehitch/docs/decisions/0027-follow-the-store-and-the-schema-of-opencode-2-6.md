# 0027. Follow the store and the schema of OpenCode 2.6

Status: Accepted
Date: 2026-12-25

## Context

rehitch wrote OpenCode bundles and read `opencode.db` in a form taken from documentation, and accepted OpenCode `2.0.x`. No installed copy had ever checked it. Child sessions left the original files out of a bundle, because an import restored the parent alone. [0005. Import OpenCode bundles via public CLI and never write private SQLite tables](0005-import-opencode-via-public-cli-not-direct-sqlite.md) stands.

## Evidence

The source of OpenCode 2.6.7 and the empty database an installed 2.6.7 creates were compared with what rehitch did at `0f63c57`. OpenCode was not asked to import anything.

| Part | What rehitch did | What OpenCode does |
| --- | --- | --- |
| Session info | Wrote `location.path`, without project, cost, or tokens | Requires all three and `location.directory`, in 2.0.32 too |
| Tool calls | Marked each `executed` | Reads that as run by the provider and replays it as such |
| Import command | Named no folder and trusted exit code zero | Files the session under the folder it runs in, ignores the one in the file, and exits with zero when it refuses a taken ID |
| Message IDs | Kept them | Refuses a session with one it holds already |
| Database on Windows | Looked in `%LOCALAPPDATA%` | Uses `~/.local/share`, or `XDG_DATA_HOME`, on every system |
| Messages | Took the type and the content from the JSON of the row | Keeps the type in a column, the content in `session_part`, and files by hash beside the database |

A real Claude session of 11 messages, moved to OpenCode, failed five checks of the published API schema of 2.6.7 at `0f63c57`, so no import could succeed. On the changed code it passes, and so do an Antigravity session and a restored family of three sessions.

## Options considered

- Support 2.0 through 2.6 at once. Rejected because only 2.6.7 was compared in full, and `--allow-untested-cli` is there for the others.
- Take a session through `opencode session export` for a bundle. Rejected because an export would then need the program and start its server, while the database can be read without either.
- Write child sessions into the database. Rejected by record 0005.
- Change the IDs in tool calls alone. Rejected because a resumed parent can call a child by the ID it named in its own words, and OpenCode answers that such a session does not exist.

## Decision

1. The reader follows the tables of 2.6.7, and the writer passes its API schema. The version check accepts `2.6.x`.
2. A bundle holds the session and all its descendants. An import gives every one a new ID, every message too, and names the new session ID wherever the old one stood. Parents go in before their children.
3. A child must name a parent that comes before it in the bundle. Forks, reverts, and permission rules stay behind.
4. A rollback deletes the main session, and OpenCode deletes its descendants with it.
5. A session stored by OpenCode 1.x travels in the neutral form, because no 2.x release imports its messages.

## Consequences

OpenCode 2.0 through 2.5 now need `--allow-untested-cli`. An answer or a tool call that was cut off is closed in the restored copy, since OpenCode leaves an open answer out of an import. System texts, skill texts, and the reports a parent gets from its subagents do not reach another harness. The answer of a subagent does, with its run. Each session of a family starts the program twice, so a large family takes a while.
