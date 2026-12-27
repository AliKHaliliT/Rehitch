# 0040. Search attached text files for secrets

Status: Accepted
Date: 2026-12-27

## Context

[0034. Find secrets in every export and redact on request](0034-find-secrets-in-every-export-and-redact-on-request.md) left attached files out of the search. Since [0033. Carry every attached file or leave a note](0033-carry-every-attached-file-or-leave-a-note.md), a text file named in a prompt travels as an attachment, encoded and out of sight. A session in which the user wrote `@.env` was exported without a warning, and `--redact` left the file whole.

## Options considered

- Leave attached files out of a redacted export. Rejected because most of them hold no secret and belong to the conversation.
- Say that they are not searched. Rejected because the one file most likely to hold secrets is the one nobody would look for in encoded form.
- Read pictures and documents as well. Rejected because it takes a model or a parser for every format, and a promise that holds for some files is worse than a plain limit.

## Decision

1. Every attached file that is UTF-8 text is searched like the rest of the session, in every format of an export.
2. With `--redact` the file keeps its name and its place, and labels stand in it where the secrets were.

## Consequences

A redacted text file differs from the one on disk, and its checksum in a bundle or an ATIF archive is that of the redacted one. A secret in a picture, a document, or text of another encoding is still not found, and the README says so.
