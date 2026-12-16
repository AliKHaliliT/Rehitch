# 0012. Omit reasoning summaries by default when targeting Claude

Status: Accepted
Date: 2026-12-16

## Context

Live Windows validation of `claude -> antigravity -> claude` transfers with a live `agy` 1.5.31 turn showed that Claude Code loaded the converted JSONL transcript and restored image attachments cleanly, yet Anthropic's server-side `[reasoning_extraction]` safeguard returned `stop_reason: "refusal"` across `claude-opus-5-5`, `claude-sonnet-5-5`, and `claude-fable-5-2` for every follow-up prompt, including plain one-line coding questions.

## Evidence

A controlled A/B ablation on the live Windows return-hop transcript (`02661bad-a152-4ad4-bf37-a9d1b1be9de5.jsonl`, 45 records) isolated the sole trigger:

- Baseline (`02661bad-...jsonl`), containing one `<rehitch-event v="1" kind="reasoning_summary">` block (`[antigravity reasoning summary]`) inlined into assistant record 44, refused with `[reasoning_extraction]` on `claude-opus-5-5`, `claude-sonnet-5-5`, and `claude-fable-5-2`.
- Variant A (`a1a44b6b-...jsonl` and fresh copy `5bfd9a0a-...jsonl`), stripping only that single `<rehitch-event v="1" kind="reasoning_summary">` block while leaving `<rehitch-origin>`, `memory_snapshot`, `artifact_snapshot`, `subagent_run`, `state_switch`, `compact_boundary`, the restored base64 PNG, and the live `agy` user and assistant prose intact, passed with `is_error: false` and `stop_reason: "end_turn"` on `claude-opus-5-5` for both coding and session-recall prompts.

## Options considered

- Keep inlining `reasoning_summary` blocks into Claude assistant messages by default and ask users to pass an opt-out flag after hitting a refusal. Rejected because a tripped `[reasoning_extraction]` refusal poisons every subsequent turn of a resumed Claude session and breaks default out-of-the-box usability.
- Omit `reasoning_summary` blocks by default across all four target harnesses. Rejected because non-Claude targets accepted and recalled reasoning summaries cleanly during live testing and multi-hop non-Claude conversions benefit from preserving them unless the user opts out.
- Strip `reasoning_summary` text inside the Claude writer alone without removing it before window fitting. Rejected because omitted reasoning text would still consume token budget during `fit_to_target_window` and cause `verify_round_trip` count mismatches.

## Decision

Add a tri-state `include_reasoning: bool | None = None` option to `TransferOptions` and `RehitchEngine.transfer`, exposed in the CLI as the mutually exclusive flags `--include-reasoning` and `--omit-reasoning`.

1. When `include_reasoning` is `None`, `TransferService` omits `ReasoningSummaryEvent` items when targeting `"claude"` and preserves them when targeting `"antigravity"`, `"codex"`, or `"opencode"`.
2. Filtering occurs in `TransferService.transfer` before `fit_to_target_window` so omitted reasoning text never consumes token budget, `counts.reasoning_summaries_inlined` reports `0`, `counts.opaque_signatures_stripped` still reflects stripped source signatures from `raw_session`, and `verify_round_trip` stays exact.
3. `write_claude_session` also guards `ReasoningSummaryEvent` emission behind `options.include_reasoning is True` so direct adapter callers never emit third-party reasoning blocks into Claude transcripts unless explicitly requested.

## Consequences

Default transfers targeting Claude Code avoid tripping Anthropic's `[reasoning_extraction]` safeguard with zero user tuning while preserving every factual prompt, answer, tool exchange, attachment, subagent report, artifact, memory, compaction checkpoint, and model switch. Users who want reasoning summaries inlined into Claude can pass `--include-reasoning`, and users who want to exclude reasoning summaries from non-Claude targets can pass `--omit-reasoning`.
