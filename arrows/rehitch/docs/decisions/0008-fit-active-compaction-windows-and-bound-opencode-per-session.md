# 0008. Fit active compaction windows and bound OpenCode reads per session

Status: Accepted
Date: 2026-12-10

## Context

Decision [0004](0004-archive-overflow-turns-offline-instead-of-llm-summary.md) measured every session by total cumulative tokens from turn zero through the end of the file and applied one middle-eviction pass to every target harness. That single rule created three failure modes on long or compacted sessions. First, a multi-compacted transcript whose active post-compaction window fit easily inside a compaction-aware target such as Claude Code or OpenCode was still truncated and dumped to Markdown. Second, a single oversized final turn or tool dump stayed unshrunk inside the kept tail and could exceed the target model's hard limit, where even manual compaction fails. Third, checking `max_source_bytes` against the entire shared `opencode.db` database rejected every OpenCode session once combined historical sessions crossed 256 MiB, and the CLI offered no way to raise source size or record caps.

## Options considered

- Keep total-token window fitting and fixed per-harness defaults. Rejected because it discards native compaction history on Claude Code and OpenCode transfers, drops the source harness's latest LLM compaction summary under heavy tails, and under-budgets explicit `[1m]` and Gemini models.
- Call an external LLM API to re-summarize oversized sessions during transfer. Rejected for the same offline, zero-cost, deterministic reasons recorded in decision [0004](0004-archive-overflow-turns-offline-instead-of-llm-summary.md).
- Remove all source size and record limits across every adapter. Rejected because full JSONL transcripts are materialized in memory and still require defensive bounds against runaway or malformed files.

## Decision

Supersede decision [0004](0004-archive-overflow-turns-offline-instead-of-llm-summary.md) with three-tier active-window fitting, model-aware default budgets, per-session OpenCode SQLite bounding, and explicit CLI bound overrides.

1. Keep window fitting offline and deterministic in `fit_to_target_window` while measuring active tokens from the latest `CompactionEvent` onward alongside total tokens.
2. When the target natively replays from its latest compaction boundary (`claude` and `opencode`) and active tokens fit within `max_tokens`, pass the full multi-compaction timeline through unmodified with zero overflow archive.
3. When a non-replay target (`codex` or `antigravity`) receives a compacted session whose active slice plus Turn 0 and pinned state fits within `max_tokens`, archive pre-boundary epochs to Markdown and preserve the source harness's latest native `CompactionEvent` summary enriched with the archive path.
4. Reserve middle eviction for true active-window overflow, carrying the latest evicted native compaction summary inside the emitted `CompactionEvent` summary, and archive plus middle-truncate oversized tool outputs or message texts whenever the kept turns alone still exceed `max_tokens`.
5. Recognize explicit `[1m]` model suffixes on Claude and OpenCode and `gemini-` models on OpenCode in `RehitchConfig.budget_for` whenever the default harness budget is unchanged, while honoring custom `RehitchConfig` budgets and `--max-tokens`.
6. Open shared `opencode.db` databases read-only without rejecting the whole database file by size, enforcing `max_source_bytes` and `max_records` per fetched session and its direct child sessions while streaming rows.
7. Expose `--max-source-bytes` and `--max-records` on the CLI root parser and session-reading subcommands so operators can override default caps from the terminal.

## Consequences

Compacted Claude and OpenCode sessions keep their native multi-compaction history without flat Markdown dumps, Codex and Antigravity preserve the source harness's latest LLM compaction summary instead of losing it, oversized single-turn dumps stay inside the target context window, and large shared `opencode.db` stores stay readable. Native `CHECKPOINT` protobuf encoding for Antigravity and `replacement_history` encoding for Codex remain future adapter upgrades once verified against live samples.
