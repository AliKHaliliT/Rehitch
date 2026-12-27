# 0035. Move a range of turns into a new session

Status: Accepted
Date: 2026-12-26

## Context

A transfer took the whole session. A user who wants to try another road from an earlier point, or to hand over one part of a long session, had to move everything and ask the target to forget the rest.

## Options considered

- Name a point by event or message ID. Rejected because no harness shows those IDs, so the user could not pick one.
- Cut without a word. Rejected because the first prompt then refers to things the target has never seen, and the model may make up what is missing.
- Leave the memories and the plan behind with the turns that held them. Rejected because both still hold for the work after them.

## Decision

1. A turn is one prompt of the user and everything up to the next one. Turns are counted from one, and `rehitch inspect <session-id> --turns` numbers them.
2. `--turns` on a transfer and on an export keeps a range, with either end open and in either order. A range that holds no turn is refused with the number of turns there are.
3. Every memory and the latest plan of each kind from before the range come along, and so does the model that was active. The first prompt says how many turns were left out.
4. A bundle of a range holds the neutral copy alone, because the original files hold every turn.

## Consequences

The source stays as it was, so a session can be branched as often as the user likes. A kept turn can still quote one that was left out, and that text stays. The turns before the range are gone from the new session, and only the source has them.
