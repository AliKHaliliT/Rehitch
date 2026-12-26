# 0033. Carry every attached file or leave a note

Status: Accepted
Date: 2026-12-27

## Context

A session can hold files besides text. Claude Code stores documents and the files that `@name` brings in, OpenCode stores files of any type, Antigravity keeps files in a folder, and Codex holds images and audio. rehitch carried images alone. Documents of a Claude session vanished without a word, and any file of an OpenCode session went to Claude Code and Codex as an image, whatever its type.

## Options considered

- Carry images alone and say so. Rejected because a lost document changes what the conversation means, and the assistant cannot tell that something is missing.
- Convert documents to text. Rejected because a faithful conversion needs a parser for each format, and a bad one misleads.
- Leave files out silently where the target refuses them. Rejected because that is what this record ends.

## Decision

1. Files are sorted into images, text, documents, and other. The `files` setting and `--files` choose which kinds move between two harnesses, and all do by default.
2. A file the target holds stays an attachment. A text file it does not hold becomes part of the message between `[file: name]` and `[end of file]`. Every other file leaves `[file not carried over: name, reason]`.
3. A move within one harness keeps every file unless the user gives `--files`.
4. Settings live in `config.toml` in the data folder of rehitch. A setting that does not exist or cannot have its value stops the command.

## Consequences

Documents reach Claude Code as documents. A text file inside a message counts against the token budget and can be shortened like any long message. What a harness holds was read from its source or its transcripts, so a new type has to be added by hand. Claude Code keeps a bare reference for a file it later reads with a tool, and then the content is in that tool call.
