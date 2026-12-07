# Turn-graph reconstruction preserves exact conversational order across heterogeneous stores

Question: [question 1](../QUESTIONS.md)

Status: Superseded by 0005

Date: 2026-12-07

## Claim

Reconstructing active conversation graphs (`uuid`/`parentUuid` chains with compaction back-edge cycle safety in Claude Code [anthropic2026], dual `legacy` and ordinal-checked `paginated` streams in Codex [openai2026], step-indexed protobuf records in Antigravity [google2026], and `session_v2` message tables in OpenCode [opencode2026]) preserves chronological turn sequence where sequential append-order file reading duplicates branched retries or loses compacted predecessors.

## Evidence

None.

## Threats

Format revisions across new CLI releases could introduce undocumented graph link types, unlinked subagent threads, or alternate SQLite column layouts outside the modeled synthetic fixtures.
