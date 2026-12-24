# 0024. Give an imported Claude plan a name of its own

Status: Accepted
Date: 2026-12-23

## Context

Claude Code keeps the plans of all sessions in one folder. A session finds its plan by the `slug` in its transcript, and rehitch also looks for the session ID in the file name when there is no `slug`. An import installed a plan under the name the bundle gave it, unless a file of that name was there already. [0021. Keep an import apart from the sessions already stored](0021-keep-an-import-apart-from-the-sessions-already-stored.md) left that open.

## Evidence

Bundles were imported at `8057ff4` into throwaway stores. A stored session with the same `slug`, or with its ID in the name of the bundled plan, showed the plan of the bundle. When the user had a plan of that name, the imported session showed the user's plan and the bundled one was lost without a word.

The changelog of Claude Code lists "Fixed forked conversations (`/fork`) sharing the same plan file, which caused plan edits in one fork to overwrite the other". A copy of a session with another plan name is therefore something Claude Code makes itself. No session was resumed to check it.

## Options considered

- Refuse a plan whose name is taken. Rejected because importing a session on the machine it came from is ordinary use.
- Keep the old name and add the new session ID. Rejected because a name chosen by the bundle can still hold the ID of a stored session.

## Decision

1. Every `slug` in an imported transcript becomes `rehitch-<new session ID>`.
2. The plan the transcript calls its own is installed under that name. Any other plan in the bundle gets the name and a number.

## Consequences

A plan loses the readable name Claude Code gave it. A stored session never shows a plan that an import brought, and an import never shows a plan of the user's. Paths to a plan inside the conversation still name the file of the source machine.
