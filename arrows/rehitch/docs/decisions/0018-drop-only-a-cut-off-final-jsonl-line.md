# 0018. Drop only a cut-off final JSONL line

Status: Accepted
Date: 2026-12-23

## Context

Claude Code, Codex and the Antigravity IDE write a session by appending one JSON object per line. A crash or a power loss during an append leaves part of a record after the last newline, and a read that races an append can see the same. Both READMEs say such a line is handled on read and the live-validation prompts expect a clean recovery, but the reader refused the whole transcript. The Claude and Codex bundle packers parsed the raw bytes again in two copies of the same loop, so fixing the reader alone would have let a session be exported that could not be imported.

## Evidence

At `ade4c8b`, `read_bounded_jsonl` was given two complete records followed by each of these endings.

| Ending | Result |
| --- | --- |
| A record cut inside a string | `CorruptSessionError`, malformed JSON at line 3 |
| A record cut inside a two-byte character | `CorruptSessionError`, invalid UTF-8 in the transcript, since the file was decoded before it was split |
| 64 NUL bytes | `CorruptSessionError`, malformed JSON at line 3 |
| A complete record with no newline | Three records |

The fixture sessions were then cut inside their last record. The Claude, Codex and Jetski transcripts were still listed and none of them could be read. A cut subagent file removed its run from the parent session with nothing logged, and the hybrid bundle of that parent was exported and then failed its native import with `CorruptSessionError`.

## Options considered

- Skip every malformed line. Rejected because a bad line above the end may be any kind of damage, and skipping it would hide a hole in the middle of a conversation.
- Keep refusing the file. Rejected because one unfinished record would keep every finished one out of reach, in the sessions a user most needs to move.
- Drop the final line whenever it does not parse, with or without a newline. Rejected because the newline is the last byte of an append, so a line that has one was written whole and is malformed for some other reason.
- Decode with replacement characters, so that a cut character cannot fail the file. Rejected because damaged text elsewhere in the transcript would then be rewritten without an error.
- Close the open strings and braces to save part of the record. Rejected because the result would be a record the harness never wrote.

## Decision

`parse_jsonl_records` in `src/rehitch/adapters/filesystem/jsonl_io.py` turns transcript bytes into records for every JSONL reader and for both native packers.

1. It splits on the newline byte before decoding, so a cut character spoils only its own line.
2. It drops the final line when no newline follows it and it does not parse as UTF-8 JSON, which covers a tail of NUL bytes. A final line that parses is kept.
3. It logs a warning with the source and the line number, and never the content, which may be private.
4. Every other malformed line still raises `CorruptSessionError`, and so does any line over the record size limit, cut off or not.

The packers set no limits of their own, as before, since the archive store bounds a bundle's bytes and the read-back after an import applies the configured limits.

## Consequences

A session that ended in a crash reads back as its complete records, and the trim of decision [0003](0003-cut-transfers-at-the-last-settled-turn-boundary.md) then ends a transfer on the last settled turn. A library caller sees the loss in the `rehitch` log, while the command line attaches no log handler and prints nothing about it. If a harness resumes after the crash and appends to the unfinished record, the damage is no longer at the end of the file and the transcript is still refused.
