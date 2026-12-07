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

Supported: [0005. Turn-graph reconstruction verified across four harnesses](claims/0005-turn-graph-reconstruction-verified-across-four-harnesses.md).

### 2. Multi-hop provenance round-trips without nesting

Does lossless, idempotent multi-hop conversion (`A -> B -> C`) with zero wrapper nesting hold when:

- Non-portable domain events (`reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `interrupted_turn`) travel inside base64url-backed `<rehitch-origin>` and `<rehitch-event>` XML blocks
- Foreign tools use normalized `rehitch__<src>__<tool>` identifiers instead of pairwise tool translation tables

Supported: [0006. XML provenance round-trips verified across multi-hop chains](claims/0006-xml-provenance-round-trips-verified-across-multi-hop-chains.md).

### 3. Cross-OS project-slug and URI identity

Do explicit project-slug and RFC-compatible `file://` URI codecs across POSIX (`/home/...`, `/Users/...`) and Windows (`C:\Users\...`) preserve canonical working-directory identity without lossy reverse-slug corruption?

Supported: [0007. Project-slug and URI codecs verified across three operating systems](claims/0007-project-slug-and-uri-codecs-verified-across-three-oses.md).

### 4. Settled boundary trim and overflow archival integrity

Does deterministically trimming incomplete trailing tool calls or dangling user prompts at a settled turn boundary and archiving middle overflow turns to offline Markdown files keep every emitted target session structurally valid under read-back verification while preserving complete transcripts offline?

Supported: [0008. Boundary trimming and offline overflow archival verified](claims/0008-boundary-trim-and-overflow-archival-verified-offline.md).
