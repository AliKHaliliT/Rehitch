# 0022. Match notes to a workspace by path before folder name

Status: Accepted
Date: 2026-12-23

## Context

Codex keeps the notes of all projects in one `MEMORY.md`, and Antigravity keeps its knowledge items in one folder. A session read from either carries the notes about its own workspace, and a transfer hands them to another vendor. Both readers accepted a note that named the workspace path or only its folder name. Folder names repeat. A session in `client-b/api` carried what was noted about `client-a/api`, and in Codex any section with the word "api" in it.

## Evidence

Notes about `/work/client-a/api` were put into throwaway stores, and a session in `/work/client-b/api` was read at `3f1974b`. The Codex section came along although it named the other path in full. An Antigravity item came along when it referred to the folder `/work/client-a/api` itself, and stayed out when it referred to a file in it.

A section of `MEMORY.md` often has no path of its own. The heading above it names the project, as in `# Task Group` with a `cwd=` line under it. The reader did not see a first-level heading as the start of a section, so such a heading ended up in the last section of the project before it.

## Options considered

- Match the full path alone. Rejected by the owner, because a note that mentions its project only by name would no longer travel.
- Ask the disk whether another path in a note exists. Rejected because a note about a deleted project would then count as one about this workspace.
- Drop a note as soon as it names another path. Rejected because a note about two projects belongs to both.

## Decision

1. A note that names the workspace or a path inside it belongs to the workspace. A longer path that only starts the same, such as `/work/client-b/api-v2`, does not count.
2. A note that names only other places does not belong to it, whatever else it says.
3. The folder name decides for a note that names no place. A system folder, a folder where programs keep their data, such as `~/.codex`, and a folder above the workspace are no such places.
4. In Codex notes, a section without a path is about the project that the nearest heading above it names, when that is another one. A first-level heading starts a section, and a comment in a code block does not.
5. A relative path in an Antigravity reference is no longer resolved against the folder that rehitch is started in.

## Consequences

Two projects with the same folder name no longer share notes that say where they belong. A note that gives the name alone still reaches every project of that name.

The text decides, and it can look like a path without being one. A Codex section that mentions its project by name and a web route such as `/v1/orders`, and no path to the workspace, is left out. A workspace written the way Git Bash or the Windows Subsystem for Linux spells it, `/d/work/api` for `D:\work\api`, counts as another place. Both leave a note behind and give none away, and the note stays in the store it came from.
