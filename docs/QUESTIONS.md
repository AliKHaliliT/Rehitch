# Questions

This inquiry tests whether local coding-assistant sessions can convert across four tools without dropping chronological provenance, subagent context, workspace identity, or interrupted-turn safety, and without pairwise translation tables.

Primary format targets and baseline references consulted across the inquiry:

- Claude Code local JSONL transcripts, memories, and subagents [anthropic2026].
- OpenAI Codex rollouts, turn contexts, plans, and memories [openai2026].
- Google Antigravity CLI SQLite steps, brain artifacts, and knowledge items [google2026].
- OpenCode version-2 stores and export bundles [opencode2026].
- Industry adoption context [stackoverflow2026] and existing MIT converters [sessionmigrate2026] [clicontinues2026].

The experimental converter lives in [the rehitch arrow](../arrows/rehitch/README.md) documented by [the arrow manifest](arrows/rehitch.md).

### 1. Turn-graph ordering across heterogeneous stores

Does reconstructing active turn graphs preserve exact turn order across all four harnesses where naive sequential scans reorder or duplicate turns:

- Linked `uuid` and `parentUuid` chains plus compaction back-edges in Claude Code transcripts
- Dual `legacy` and ordinal-checked `paginated` rollout streams in OpenAI Codex
- Step-indexed protobuf payloads in Google Antigravity SQLite conversations
- Message tables and part order inside OpenCode version-2 stores

Opened by [claim 0001](claims/0001-turn-graph-reconstruction-preserves-exact-order.md).

### 2. Multi-hop provenance round-trips without nesting

Does encoding non-portable domain events (`reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `interrupted_turn`) inside base64url-backed `<rehitch-origin>` and `<rehitch-event>` XML envelopes and prefixing foreign tools with `rehitch__<src>__<tool>` permit lossless, idempotent multi-hop round-trips (`A -> B -> C`) with zero wrapper nesting?

Opened by [claim 0002](claims/0002-xml-provenance-envelopes-round-trip-across-hops.md).

### 3. Cross-OS project-slug and URI identity

Do explicit project-slug and RFC-compatible `file://` URI codecs across POSIX (`/home/...`, `/Users/...`) and Windows (`C:\Users\...`) preserve canonical working-directory identity without lossy reverse-slug corruption?

Opened by [claim 0003](claims/0003-project-slug-and-uri-codecs-preserve-cwd-identity.md).

### 4. Settled boundary trim and overflow archival integrity

Does deterministically trimming incomplete trailing tool calls or dangling user prompts at a settled turn boundary and archiving middle overflow turns to offline Markdown files keep every emitted target session structurally valid under read-back verification while preserving complete transcripts offline?

Opened by [claim 0004](claims/0004-boundary-trim-and-overflow-archival-pass-verification.md).
