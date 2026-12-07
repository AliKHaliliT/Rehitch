# XML provenance envelopes round-trip across hops without wrapper nesting

Question: [question 2](../QUESTIONS.md)

Status: Superseded by 0010

Date: 2026-12-07

## Claim

Encoding non-native events (`reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `interrupted_turn`) inside `<rehitch-origin>` and `<rehitch-event>` blocks backed by base64url JSON metadata [ietf2006] [ietf2017] and naming foreign tool calls `rehitch__<src>__<tool>` preserves zero event drop and zero nested wrapper inflation across multi-hop (`A -> B -> C`) conversions across all four harnesses.

## Evidence

None.

## Threats

A downstream harness that strips XML-like tags or mutates assistant text blocks before writing them back to disk could break attribute parsing, and tool names exceeding sixty-four characters require hash truncation plus metadata sidecar lines.
