# 0026. Restore Antigravity child conversations as conversations

Status: Accepted
Date: 2026-12-25

## Context

An Antigravity subagent runs in a conversation of its own, with its own database, brain folder, and summary row. The row names the conversation that started it. A bundle left the native files out for such a session, so an import rebuilt it from the neutral copy, and the child arrived as text inside its parent.

[0021. Keep an import apart from the sessions already stored](0021-keep-an-import-apart-from-the-sessions-already-stored.md) lets a subagent that travels with its session name its new parent. It also forbids an import to touch a stored session, and whoever wrote the bundle chooses every ID in it.

## Evidence

Three conversations, each started by the one before and each naming all three IDs in its steps, were moved at `0f63c57` between throwaway stores with the change applied. All three arrived under new IDs with their links, their brain folders, and the same answers. A bundle whose child named a stored conversation as its parent was refused, and the store was as before. No Antigravity was started, and no database of a real child was at hand.

## Options considered

- Restore the parent alone and keep the runs as text in it. Rejected because the parent then has steps that name conversations the machine lacks.
- Keep the IDs of the children. Rejected because a second import on one machine would collide, and a stored conversation could gain or lose a child.
- Leave the old IDs inside the steps. Rejected because on the source machine they still name the original child, so a resumed copy could reach into it.
- Drop a child that cannot be restored and move the rest. Rejected because the session would read back with one run less than it had, and nobody would be told where it matters.
- Keep the rows of `parent_references` in a child. Rejected because what they hold has not been decoded, and a forged one could name a stored conversation.

## Decision

1. A hybrid bundle holds every descendant of an Antigravity session under `native/antigravity/children/<number>/`, with its database, its summary, and its brain files. The databases of a family share one size limit, and so do its brain files.
2. Every child gets a new ID, under `--preserve-id` as well. Its nesting depth is counted from the session of the bundle.
3. Old IDs of the family are replaced by the new ones in every text and blob of its databases. Both have 36 bytes, so the protobuf messages around them stay valid. A session without children is not rewritten this way.
4. A child must descend from the session of the bundle. Any other is refused with `CorruptSessionError`, and so is one whose database fails the check of [0020. Refuse a bundled Antigravity database that can run SQL](0020-refuse-a-bundled-antigravity-database-that-can-run-sql.md).
5. An export tries each child as an import would. When one fails, the whole family travels in the neutral copy as before, and a warning names the child.
6. The read-back compares the prompt, the status, the steps, and the answer of each run, with the new IDs in place of the old.

## Consequences

An older rehitch reads such a bundle, finds no run after a native import, and rolls it back with the advice to use `--mode canonical`. A child that worked in a folder of its own is bound to the workspace of the import, like its parent. A status such as running is kept, so an export taken while a child works restores a child that looks busy. IDs of trajectories inside the steps still name those of the source machine.
