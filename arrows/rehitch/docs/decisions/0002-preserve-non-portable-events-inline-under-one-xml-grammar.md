# 0002. Preserve non-portable events inline under one XML grammar

Status: Accepted
Date: 2026-12-07

## Context

Each AI coding harness persists a different subset of non-conversational state: Claude Code stores signed thinking blocks and subagent files, Codex stores encrypted reasoning blobs and rollout turn contexts, Antigravity stores protobuf steps and workspace brain artifacts, and OpenCode carries explicit mode and model switch parts. Maintaining pairwise translation tables across all sixteen harness pairs breaks whenever a harness evolves, while dropping non-native records destroys session provenance.

## Decision

Serialize non-native events inline under a single base64url-backed XML envelope grammar paired with prefixed foreign tool identifiers:

1. Prepend a `<rehitch-origin v="1" meta="...">` header once on the initial user message carrying the chronological `OriginStamp` hop chain.
2. Emit non-native timeline events at their exact `turn_index` inside `<rehitch-event v="1" kind="..." meta="...">` tags containing both human-readable text and canonical base64url JSON metadata, escaping embedded wrapper tags inside the rendered prose body.
3. Prefix cross-harness native tool identifiers as `rehitch__<source_harness>__<tool>` bounded to sixty-four characters, appending a hash digest and `[rehitch-tool-meta: ...]` output header only when sanitization or length truncation occurs.
4. Decode both tags and tool prefixes during every harness read so consecutive `A -> B -> C` transfers reconstruct canonical objects directly without wrapper nesting.

## Consequences

Harnesses that lack native schema slots for subagents, artifacts, state transitions, memories, or interrupted-turn notices still preserve every fact chronologically for both human inspection and downstream model continuation while keeping multi-hop conversions idempotent.
