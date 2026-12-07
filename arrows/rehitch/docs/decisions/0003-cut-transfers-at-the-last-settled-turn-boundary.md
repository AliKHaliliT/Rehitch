# 0003. Cut transfers at the last settled turn boundary

Status: Accepted
Date: 2026-12-07

## Context

Users frequently invoke `/rehitch` mid-turn or immediately after a rate limit, streaming cutoff, or interrupted bash tool invocation. Forwarding an open `tool_use` without its paired `tool_result` or leaving an unanswered trailing `UserMessageEvent` violates strict turn alternation in Claude Code, Codex, and Antigravity.

## Decision

Normalize every canonical timeline before fitting and serialization so emitted replay histories always terminate cleanly at a settled conversational turn:

1. Remove the active final turn when `exclude_current_turn` is set and the prompt invokes `/rehitch` or lacks completion, recording an `InterruptedTurnEvent` with reason `excluded_rehitch_turn`.
2. Strip trailing incomplete tool calls marked `incomplete_tool_call` along with any unclosed assistant preamble in that step, emitting an `InterruptedTurnEvent` noting the trimmed tool name.
3. Strip trailing unanswered user prompts or partial non-assistant tail steps, appending an explicit warning marker inside the prior settled turn.
4. Raise `EmptyTimelineError` if zero settled user and assistant pairs remain.

## Consequences

Target harnesses always open on disk in a consistent state ready for the user's next prompt while warning the downstream agent to check repository state for partial edits.
