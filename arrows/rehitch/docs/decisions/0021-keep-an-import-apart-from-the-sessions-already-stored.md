# 0021. Keep an import apart from the sessions already stored

Status: Accepted
Date: 2026-12-23

## Context

A native import puts the files of a bundle beside the sessions a harness already has. The IDs in records, file names, and parent links decide which file belongs to which session. [0017. Refuse unsafe IDs, names, and network paths from a bundle](0017-refuse-unsafe-ids-names-and-network-paths-from-a-bundle.md) made these values safe to put into a path or a command. Nothing asked whose session they name.

The adversary is the one of that record, and also knows the ID of a stored session, as anyone does who was ever sent a bundle of it. An honest bundle can do the same harm, because the session it carries may be on the importing machine already.

## Evidence

Bundles made from the fixtures were imported at `3362dd9` into throwaway stores that held a session. No harness was started, and a stand-in for the OpenCode CLI wrote to a database.

| Import | Result |
| --- | --- |
| A Claude task list recorded as `<stored ID>-agent-<stored ID>.json` | The stored session showed the list. |
| A Codex rollout with a stored session as its parent, which is also what a subagent exported by its own ID looks like | The stored session gained a run, and a plain listing left the import out. |
| An OpenCode bundle with a stored session in `info.parentID` | The stored session gained a run. |
| A Claude manifest that names one ID over records that carry a stored one | The import was reported as verified under an ID that no session had, and the stored ID matched two. |
| One bundle twice under `--preserve-id`, the second time into another workspace for Claude and under another date for Codex | Both copies were stored, and their ID resolved to neither. |
| An Antigravity ID that has a brain folder or a summary row and no database, under `--preserve-id` | The folder gained files, and the row was replaced. |
| A stored Claude ID in capitals, under `--preserve-id` on Windows | The stored session showed the task list of the import. |
| Memories under a manifest that says there are none, with `--sync-memories` | They went into the memory file that every session of the project reads. |

A stored ID was then planted in each string of the fixture bundles and in parent fields they lack, one at a time, plainly and under `--preserve-id`, and in the manifest under `--sync-memories` as well. At `3362dd9`, 24 of these 3,023 imports changed how the stored session reads or mixed up two IDs. On the changed code 6 do, all through the plan file named under Consequences.

## Options considered

- Replace the stored session under `--preserve-id`. Rejected because the flag asks to keep an ID, not to give up a session, and the stored one may hold work that the bundle lacks.
- Keep a parent link when the store has the parent, so that a subagent exported alone returns to its session. Rejected because only the bundle vouches for the link, and following it changes a session that the user did not name.
- Rewrite only the ID that the manifest names in a Claude transcript. Rejected because a transcript that continues an older session has records under several IDs, and the last one is read as the ID of the session.
- Install a foreign task list under the new ID, and leave denied memories out. Rejected because no export writes such a bundle, and the user should learn that it is damaged or forged.

## Decision

1. The read-back after a native import compares the session ID with the one the import reports, in every harness, and a difference rolls the import back.
2. Under `--preserve-id` the bundle service refuses an ID that the target harness lists, whatever its letter case, with `TargetConflictError`. It does so before anything is created and in a dry run too. The OpenCode and Antigravity packers also look for what a listing leaves out.
3. Every `sessionId` of an imported Claude transcript becomes the new ID, and a record without one stays without. A task list whose recorded name does not start with the bundle's own ID is refused with `CorruptSessionError`.
4. The primary file of an import names no parent. Codex loses both parent fields and the marks of a subagent, OpenCode loses `info.parentID`, and Antigravity loses the rows of `parent_references`, which rehitch never reads. A subagent that travels with its session still gets the new ID as its parent.
5. A bundle that carries memory snapshots or project memory files its manifest denies is refused with `CorruptSessionError`, whether or not a sync was asked for.

## Consequences

A second import on a machine that has the session works without the flag and gives a copy. A subagent exported alone becomes a session that a plain listing shows, and nothing in it says any more where it came from. `--preserve-id` reads the metadata of every session the harness has stored, as a listing does.

A Claude plan file is still installed under the name the bundle gives it when no such file exists. A stored session whose `slug` is that name, or which has no `slug` and finds its ID in it, then shows the plan. Closing this takes a new `slug` for the imported transcript, and that has to be tried against Claude Code first. The steps of an imported Antigravity conversation still name the source conversation in references that rehitch does not read, and what `agy` does with them is not known. The `imported_memories.md` in an Antigravity brain folder belongs to one session and counts as a brain file, so an export with `--no-memories` still carries it, and an import writes it into the brain folder of the new session.
