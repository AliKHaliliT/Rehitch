# The Questions

This inquiry asks whether local coding-assistant sessions can convert across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode without dropping chronological provenance, subagent context, workspace identity, or interrupted-turn safety, and without pairwise translation tables. It is answered when all four format and fidelity hypotheses hold across every pairwise route, multi-hop chain, operating-system path convention, and offline boundary or overflow case in reproducible offline tests.

## Why it is worth asking

Each local AI coding harness stores transcripts, tool exchanges, subagents, artifacts, and memories in an incompatible native layout. Claude Code writes parent-linked JSONL graphs with compaction back-edges [anthropic2026], OpenAI Codex writes `legacy` and `paginated` rollout streams [openai2026], Google Antigravity stores protobuf steps in WAL-mode SQLite databases beside brain artifacts and knowledge items [google2026], and OpenCode stores version-2 SQLite tables and `SessionTransfer.Data` JSON bundles [opencode2026]. Practitioner surveys confirm multi-tool terminal agent workflows [stackoverflow2026]. Prior open-source projects established clean-room format documentation and read-only Markdown continuation prompts [sessionmigrate2026] [clicontinues2026], while leaving cross-platform Antigravity `1.5.x` synthesis, rich non-native event preservation, and idempotent multi-hop provenance open. The experimental converter lives in [the rehitch arrow](../arrows/rehitch/README.md) documented by [the arrow manifest](arrows/rehitch.md).

## The questions

### 1. Does reconstructing active turn graphs preserve exact conversational order across all four harnesses where naive sequential scans reorder or duplicate turns?

- Supported. Verified across linked `uuid` and `parentUuid` chains with compaction back-edges in Claude Code, dual `legacy` and ordinal-checked `paginated` streams in Codex, step-indexed protobuf payloads in Antigravity, and `session_v2` message tables in OpenCode in [0009. Turn-graph reconstruction verified across four harnesses](claims/0009-turn-graph-reconstruction-verified-across-four-harnesses.md).

### 2. Does encoding non-portable events inside base64url XML envelopes and normalized `rehitch__<src>__<tool>` identifiers round-trip across multi-hop chains without wrapper nesting or prefix stacking?

- Supported. Verified across all sixty-four two-hop chains, a four-harness ring, and all sixteen signature-redaction routes in [0010. XML provenance round-trips verified across multi-hop chains](claims/0010-xml-provenance-round-trips-verified-across-multi-hop-chains.md).

### 3. Do explicit project-slug and RFC-compatible `file://` URI codecs across POSIX and Windows preserve working-directory identity without lossy reverse-slug corruption?

- Supported. Verified across Linux, macOS, and Windows store locators, forward Claude slugging, Hypothesis `file://` round-trips, and zero Unix-only stdlib imports in [0011. Project-slug and URI codecs verified across three operating systems](claims/0011-project-slug-and-uri-codecs-verified-across-three-oses.md).

### 4. Does trimming unsettled trailing turns and archiving overflow middle turns offline keep every emitted target session valid under read-back verification without data loss?

- Supported. Verified across settled turn-boundary trimming, offline Markdown archival, and byte-for-byte rollback on failed verification in [0012. Boundary trimming and offline overflow archival verified](claims/0012-boundary-trim-and-overflow-archival-verified-offline.md).
