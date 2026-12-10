# 0004. Archive overflow turns offline instead of LLM summary

Status: Superseded by [0008](0008-fit-active-compaction-windows-and-bound-opencode-per-session.md)
Date: 2026-12-07

## Context

Long coding sessions from larger-context harnesses such as Antigravity can exceed the comfortable prompt budget of Claude Code, Codex, or OpenCode. Calling an external LLM API to summarize overflowing turns adds network dependencies, monetary cost, latency, and nondeterminism.

## Decision

Keep context fitting 100 percent offline and deterministic in `fit_to_target_window`:

1. Estimate event token budgets from serialized UTF-8 byte lengths plus attachment surcharges.
2. When estimated tokens exceed the target harness budget, render the complete unfitted timeline to a local archival Markdown file under the resolved `rehitch` data directory through the active transaction journal.
3. Pin Turn 0, all carried memories, the latest artifact snapshot per kind, middle state switches, and a tail filled backward up to sixty-five percent of the target budget on clean turn boundaries.
4. Replace evicted middle turns with one explicit `CompactionEvent` naming the turn span, touched file paths, compacted subagent outcomes, and the local archive file path.

## Consequences

Transfers require zero API keys, zero network connectivity, and zero external token charges while leaving every evicted line readable on disk on demand.
