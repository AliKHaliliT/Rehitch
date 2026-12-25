# 0025. Put Codex's own heading before the user's words

Status: Accepted
Date: 2026-12-24

## Context

rehitch puts the origin header, and a block for every event Codex cannot store, in front of the first user message of a session it writes. Codex titles a session with its first user message, so its list showed the header instead of what the user had asked. rehitch also writes the title of the session as a `thread_name_updated` record.

## Evidence

Two throwaway sessions were moved into Codex 0.180.0 on Windows at `cd332aa`. Its app server listed both, with the filters of the resume picker and without them, and `codex exec resume` continued both with correct recall. Each had `"name": null` and a preview that began with `<rehitch-origin v="1" meta=`.

The source of Codex 0.180.0 explains it. The list reads the rollout files and adds the rows its database lacks, so a transferred session needs no row from rehitch. A `thread_name_updated` record is no longer read. The title and the preview are the first user message from the end of `## My request for Codex:` on, or the whole message without that heading. Codex puts the heading between context and request itself, and the sources of 0.144.4 and 0.100.0 hold it too.

## Options considered

- Add the title to `session_index.jsonl`, from which Codex seeds the name of a session. Rejected because the file belongs to all sessions and is written under a lock of Codex's own.
- Add a row to the database of Codex. Rejected because its schema changes between releases, and Codex adds the row itself.
- Show the bare words in the `user_message` event and keep the header in the `response_item` alone. Rejected because Codex pairs the two by equal text when it rewinds an older session, and so does the reader of rehitch.

## Decision

1. A user message that rehitch puts something in front of carries `## My request for Codex:` on a line of its own before the user's words.
2. The reader drops that line only where it follows an origin header or an event block.

## Consequences

The list of Codex shows what the user asked. The model sees one more line in such a message, in a form Codex writes itself. The title a session had in its old harness still does not reach the list. An older rehitch that reads such a rollout keeps the heading as part of the message.
