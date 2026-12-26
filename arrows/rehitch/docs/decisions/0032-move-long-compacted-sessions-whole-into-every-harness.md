# 0032. Move long compacted sessions whole into every harness

Status: Accepted
Date: 2026-12-26

## Context

Codex was the last harness for which rehitch archived the older part of a long compacted session. [0008. Fit active compaction windows and bound OpenCode reads per session](0008-fit-active-compaction-windows-and-bound-opencode-per-session.md) introduced that tier, and [0029. Move long compacted sessions into Antigravity whole](0029-move-long-compacted-sessions-into-antigravity-whole.md) took Antigravity out of it.

## Evidence

Synthetic sessions with a marker word in each place were moved at `9f0a7ae` and resumed with Codex 0.180.0 on Windows and the model `gpt-6-luna`. The markers were looked up in the requests that Codex writes to a local trace.

| Session | Size (estimate) | Input tokens | Tool result and answer before the latest compaction | Summary and all that follows |
| --- | --- | --- | --- | --- |
| One compaction | 30,585 | 13,160 | Not sent | Sent |
| Two compactions | 30,726 | 13,224 | Not sent | Sent |
| One compaction | 701,344 | 13,156 | Not sent | Sent |

The user messages from before the compaction were sent, and so was the older of two summaries. The source of 0.180.0 says why. Codex rebuilds its history at a compaction from the summary and the newest user messages, up to 20,000 tokens, and its own replay turns a summary into a user message.

## Options considered

- Keep the tier for a harness to come. Rejected because no path of the code would reach it.
- Leave the kept prompts out of the estimate. Rejected because 20,000 tokens on top of a full budget come close to the window of 258,400 that Codex reported.

## Decision

1. A compacted session whose part since the latest compaction fits moves whole into every harness. The tier that archived the older part is removed.
2. The prompts that Codex and Antigravity still send, up to 20,000 and 10,000 tokens, count against the budget.

## Consequences

An archive is written only when the active part itself is too long. A session just below the budget can now go to that tier because of its earlier prompts.
