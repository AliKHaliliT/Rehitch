# 0030. Accept OpenCode 2.1 through 2.6

Status: Accepted
Date: 2026-12-26

## Context

[0027. Follow the store and the schema of OpenCode 2.6](0027-follow-the-store-and-the-schema-of-opencode-2-6.md) accepted `2.6.x` alone, because no other release had been compared.

## Evidence

A real Claude session and a restored OpenCode session, both written by rehitch at `5f1665a`, were checked against the API schema that the last release of each minor version publishes.

| Release | Both sessions pass | Message type in a column | Content in `session_part` | `--directory` on import |
| --- | --- | --- | --- | --- |
| 2.0.32 | No, a shell status and signed reasoning differ | Yes | No | Yes |
| 2.1.4 | Yes | Yes | No | Yes |
| 2.2.7, 2.3.2, 2.4.6, 2.5.1 | Yes | Yes | Yes | Yes |

The reader takes the content from `session_part` where the table exists and from the message where it does not. Only 2.6.7 was run.

## Options considered

- Accept every 2.x release. Rejected because 2.0 refuses the output, and a release to come can change the schema.
- Install each release and run it. Rejected because OpenCode updates itself, so few people stay on an old one.

## Decision

`2.1.x` through `2.6.x` are accepted. Every other release needs `--allow-untested-cli`.

## Consequences

OpenCode 2.7 will be refused until its schema has been compared.
