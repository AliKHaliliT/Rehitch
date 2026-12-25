# 0029. Move long compacted sessions into Antigravity whole

Status: Accepted
Date: 2026-12-26

## Context

A compacted session that is too long, while the part since its latest compaction fits, goes into Claude Code and OpenCode whole, because both read from that compaction on. [0013. Map native Antigravity CHECKPOINT protobuf steps](0013-map-native-antigravity-checkpoint-steps.md) kept Antigravity out until it was measured whether `agy` does the same at a checkpoint that rehitch wrote. Until then the older part went into an archive.

## Evidence

Synthetic sessions with a marker word in each place were moved at `9663842` and resumed with agy 1.6.2 on Windows and the model `gemini-4-carbon-low`. `agy` records the messages it sent for its latest reply in `gen_metadata`, and the markers were looked up there.

| Session | Size (estimate) | Input tokens | Tool result and answer before the latest checkpoint | Summary and all that follows |
| --- | --- | --- | --- | --- |
| One checkpoint | 229 | 13,175 | Not sent | Sent |
| Two checkpoints | 370 | 13,210 | Not sent, nor the older summary | Sent |
| One checkpoint, resumed | 701,344 | 13,177 | Not sent | Sent |
| The same, resumed again | 701,344 | 13,402 | Not sent | Sent |

A conversation that `agy` compacted itself behaved the same. The user prompts from before the checkpoint were sent in every case, because the checkpoint lists them.

## Options considered

- Keep the archive for Antigravity. Rejected because it takes the older part out of the conversation to guard against something that does not happen.
- List every earlier prompt in the checkpoint, as `agy` does. Rejected because they are sent, and hundreds of long ones could exceed the window that the fitting has just kept.

## Decision

1. Antigravity joins Claude Code and OpenCode in the first tier.
2. A checkpoint lists the newest prompts, each cut at 2,048 characters, up to 40,000 characters in all.

## Consequences

Codex alone still gets the older part as an archive. Nothing in front of the latest checkpoint reaches the model, the origin header and the memories of the first turn included, as in the other two harnesses. The memories also lie in `imported_memories.md` of the brain folder. The prompts in a checkpoint are not part of the token estimate and add up to about 10,000 tokens.
