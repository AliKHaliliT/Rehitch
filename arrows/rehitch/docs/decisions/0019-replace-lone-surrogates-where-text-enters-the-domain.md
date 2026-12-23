# 0019. Replace lone surrogates where text enters the domain

Status: Accepted
Date: 2026-12-23

## Context

JavaScript strings are UTF-16, so a harness that cuts text by length can keep one half of an emoji. That half is a lone surrogate, and JSON records it as an escape such as `\ud83d`. Python reads the escape into a string that UTF-8 cannot store, and rehitch carried it as far as the first write and failed there with an untyped error. Codex keeps tool arguments as JSON inside a JSON string, where the escape is plain ASCII until a writer parses it.

Paths bring the same characters. A file name that does not decode on Linux reaches Python as lone surrogates, and Windows allows a folder name cut the same way. Such a path must still open its file.

## Evidence

At `20fb982` one session was given `\ud83d` in one place at a time.

| Place | Transfer to each of the four harnesses | Export | Catalog refresh |
| --- | --- | --- | --- |
| User, assistant, tool output, tool argument or compaction text | `UnicodeEncodeError` | `PydanticSerializationError` | Indexed |
| Title | `UnicodeEncodeError` | `PydanticSerializationError` | No session of that harness indexed |
| Workspace path | `UnicodeEncodeError` | `PydanticSerializationError` | No session of that harness indexed |
| Name of a project memory file | `UnicodeEncodeError` | `PydanticSerializationError` | Indexed |

With the types below in place, the best of twelve reads of a 127 MB transcript with non-ASCII text in every message took 1.17 s, against 1.08 s before. ASCII text costs nothing to check, because Python already knows it is ASCII.

## Options considered

- Keep the half and write it as its JSON escape. Rejected because only JSON can hold it. Antigravity stores protobuf, an overflow archive is Markdown, and Codex parses with serde_json, which refuses a line over one lone surrogate escape.
- Refuse the session with a typed error. Rejected because one damaged character would keep a whole session from moving.
- Replace it in each writer. Rejected because every writer, the exporter and the catalog had missed it, and the next one could miss it too.
- Clean paths like text. Rejected because a path with a changed name no longer opens its file.

## Decision

1. `EncodableText` replaces each lone surrogate with U+FFFD when a model is built. Two halves that meet become their character.
2. `EncodableJson`, the type of `arguments_json`, also replaces an escape that would become a lone surrogate once parsed, and leaves every other byte as it was.
3. `NativePath` keeps a path exact in memory and replaces only when the path is serialized as JSON. Code that puts a path into other text replaces there. The archive path of a compaction is text, because it is read out of the summary and nothing opens it.
4. An import into the same harness loses nothing. Its JSON is encoded with `backslashreplace`, which writes a lone surrogate back as the escape it came from. The Claude and OpenCode writers keep a workspace path exact in the same way, and the Codex writer does not, for the reason above.

The three types live in `domain/schemas/text`, and every string a session, a listing row or a bundle manifest holds has one of them.

## Consequences

A transferred session shows U+FFFD where its source held half a character. A string field added to those models without one of the three types fails the property test by name. `model_copy(update=...)` still skips validation, so code that adds outside text to a finished event has to build the event again.
