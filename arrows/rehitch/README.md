# rehitch

![CI](https://github.com/AliKHaliliT/Rehitch/actions/workflows/ci.yml/badge.svg) ![Python 3.14+](https://img.shields.io/badge/python-3.14%2B-3776AB) ![License: MIT](https://img.shields.io/badge/license-MIT-green) ![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-informational)

An open-source local session converter and cross-machine bundler that transfers AI coding-assistant histories across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode while preserving chronological provenance, replayable tool chains, subagents, artifacts, and memories.

Built from [Keel](https://github.com/AliKHaliliT/My-Styles/tree/main/Keel), the package template of the My-Styles family, and hosted as an arrow of the [Rehitch](../../) inquiry. It carries Keel's hexagonal architecture, strict import contracts, offline test suite, and documentation spine whole under this arrow's own jurisdiction. Local session stores and offline `.rehitch` archive files across Linux, macOS, and Windows are in scope; hosted cloud services and remote session sync stay outside this package.

## The Philosophy: Why Does This Exist?

Developers often move mid-task across local AI coding harnesses or across machines when a session reaches a usage limit, when switching models for debugging or review, when picking up work on another computer, or when pairing one tool's planning workflow with another's execution loop. Without native store conversion and workspace remapping, switching tools or hosts either starts a blank session that repeats file reads and loses failed hypotheses, pastes a flattened summary that strips tool structure and attachments, or breaks project slugs and `file://` Uniform Resource Identifier (URI) paths on the second machine.

`rehitch` is an independent clean-room open-source tool shaped by ideas from several projects in this space (see [NOTICE](NOTICE)). We thank [xhluca/session-migrate](https://github.com/xhluca/session-migrate) for inspiring clean-room multi-harness format specifications, bounded parsers, and metadata-only cataloging, and [yigitkonur/cli-continues](https://github.com/yigitkonur/cli-continues) for demonstrating low-friction cross-CLI continuation workflows. Alongside other native converters, first-party `/import` commands, and open trajectory schemas summarized below, those projects clarify the open engineering gaps `rehitch` addresses.

### Related Approaches, Inspirations, and Open Gaps

| Ecosystem approach | Representative tools | Ideas that inspire `rehitch` | Technical trade-offs and open gaps | How `rehitch` approaches them |
| --- | --- | --- | --- | --- |
| Read-only briefing and prompt-injection tools | [yigitkonur/cli-continues](https://github.com/yigitkonur/cli-continues), `wilbeibi/catchup`, `hacktivist123/agent-session-resume` | Smooth cross-CLI handoff ergonomics and workspace context forwarding | Do not write native target stores; inject a truncated Turn-0 Markdown summary into a fresh conversation, leaving replayable tool chains, attachments, and native compaction checkpoints behind | Writes native resumable target stores across all sixteen ordered routes with full replayable tool exchanges, attachments, and native compactions |
| Native local store converters | [xhluca/session-migrate](https://github.com/xhluca/session-migrate), [casr](https://github.com/Dicklesworthstone/cross_agent_session_resumer), [1va7/opal-bridge](https://github.com/1va7/opal-bridge), [aytzey/showagent](https://github.com/aytzey/showagent) | Clean-room format notes and metadata cataloging (`session-migrate`), atomic backup with read-back verification (`casr`), Claude/Codex state mapping (`opal-bridge`), and terminal inspection (`showagent`) | `session-migrate` is Linux-only, pins Antigravity writes to exact `1.1.16` and `1.4.12` binaries while `agy` is stopped, and omits Antigravity compactions, images, subagents, memories, and artifacts; `casr` and `showagent` treat Antigravity as read-only (`casr` also treats OpenCode 1.x and 2.x as read-only, and `showagent` drops tool calls); `opal-bridge` uses pairwise two-harness tool maps | Runs on Linux, macOS, and Windows; writes Antigravity `1.5.x` and `1.6.x` concurrently under SQLite write-ahead log (WAL) locks with native `CHECKPOINT` steps and brain Portable Network Graphics (PNG) round-trips; replaces pairwise maps with one self-unwrapping provenance grammar |
| Hosted continuity platforms | SpecStory, Entire, Oathe | Local Markdown archiving, Git-linked checkpoints, and verification-aware handoffs | SpecStory documents that it does not synthesize Antigravity command-line interface (CLI) stores and requires cloud sync across machines; Oathe tracks external tasks without copying transcripts | Runs offline on local disk stores with zero cloud accounts, zero network calls, full Antigravity `1.5.x` and `1.6.x` synthesis, and self-contained `.rehitch` archives for offline cross-machine moves |
| First-party vendor imports | Codex `/import`, Claude Code `/import`, Antigravity `agy plugin import`, OpenCode 2.0 export/import | Validated portable bundle schemas (`SessionTransfer.Data` in OpenCode 2.0) | Codex `/import` pulls up to 50 recent 30-day chats strictly one way into Codex; Claude `/import` and Antigravity migration copy settings and skills without transcripts; OpenCode bundles target OpenCode alone | Supports symmetric bidirectional transfers, multi-hop return chains (`A -> B -> C -> A`), and offline `.rehitch` bundles across all four harnesses |
| Open protocols and trajectory schemas | Agent Client Protocol (ACP), Agent Host Protocol (AHP), Agent Trajectory Interchange Format (ATIF v1.8), Model Context Protocol (MCP) | Structured representations for subagents, multimodal observations, and compaction replacement boundaries (`ATIF`) | ACP leaves disk persistence private to each agent; AHP attaches clients to one running host; ATIF logs trajectories one way for evaluation and training rather than live CLI resumption | Synthesizes native local disk formats each CLI resumes directly today |

### What rehitch Contributes

- **Cross-platform native Antigravity `1.5.x` / `1.6.x` and OpenCode `2.0.x` synthesis:** Runs natively on Linux, macOS, and Windows, updates `conversation_summaries.db` concurrently while `agy.exe` holds its WAL file open, populates `raw_summary` Protocol Buffers (protobuf) metadata, emits native `step_type = 23` `CHECKPOINT` steps, round-trips PNG attachments through confined brain storage, and imports validated OpenCode 2.0 `SessionTransfer.Data` bundles via the public CLI.
- **One self-unwrapping provenance grammar instead of pairwise tool tables:** Encodes non-native records inside base64url Extensible Markup Language (XML) `<rehitch-origin>` and `<rehitch-event>` envelopes and prefixes foreign tools deterministically as `rehitch__<source>__<tool>`, preventing nested wrappers, stacked prefixes, and duplicate memories or artifacts across multi-hop chains (`A -> B -> C -> A`).
- **Offline hybrid `.rehitch` cross-machine bundles:** Packages any session into a deterministic, SHA-256 verified ZIP archive carrying both `canonical.json` and optional raw `native/` files, enabling bare same-harness moves (`A -> bundle -> A`) with workspace path, Claude project slug, and `file://` URI remapping alongside cross-harness imports (`A -> bundle -> B`), credential-scrubbed git hints, missing-workspace refusal, and hardened Zip-Slip, symlink, and Zip-Bomb checks.
- **Ten-event-kind fidelity paired with provider-safeguard hygiene:** Preserves user turns, assistant turns, tool exchanges, subagents, plans and checklists, workspace memories, mid-session model switches, compactions, attachments, and interrupted-turn notices while stripping cryptographic signatures on every cross-vendor route and omitting foreign prose reasoning summaries by default when targeting Claude Code.
- **Settled turn-boundary trimming, three-tier offline window fitting, and atomic rollback:** Cuts unfinished tool calls and active `/rehitch` prompts cleanly, passes multi-compacted sessions straight through to replay-capable targets when the active window fits, archives true overflows to local Markdown without calling a Large Language Model (LLM), and rolls back every file and SQLite row if post-write read-back parity fails.

## The Domain: Cross-Harness Session Portability

Moving an active coding session across four independent local harnesses, or across two hosts with different operating systems and repository layouts, requires separating recoverable disk state from provider-restricted or cryptographically sealed data, respecting each vendor's storage invariants, and normalizing edge cases offline.

### 1. Field Boundaries: Recoverable, Provider-Restricted, and Cryptographically Impossible

| Boundary class | Session data | Why it lands in this class | How `rehitch` treats it |
| --- | --- | --- | --- |
| Recoverable natively or via provenance | User and assistant messages, tool calls and outputs, error flags, turn-graph order, subagents, plans, checklists, workspace memories, native compaction summaries, model switches, inline raster images, git branch, and workspace path | Persisted in plaintext JavaScript Object Notation Lines (JSONL), SQLite tables, Markdown sidecars, or unencrypted protobuf steps on local disk | Reconstructed into one canonical timeline and written natively or inside lossless `<rehitch-event>` envelopes |
| Provider-restricted or cold on transfer | Third-party prose reasoning summaries, provider prompt-cache prefixes, live background processes, and open terminal sessions | Anthropic's server-side `[reasoning_extraction]` safeguard refuses resumed Claude sessions that inline foreign prose reasoning summaries; prompt caches stay vendor-local; ephemeral operating system (OS) processes do not persist on disk | Omits foreign reasoning summaries by default when targeting Claude (opt-in via `--include-reasoning`) while preserving them on other targets; records persisted command output only |
| Cryptographically or offline impossible across vendors | Cryptographic reasoning signatures (Claude `thinking.signature`, Codex `encrypted_content`, Antigravity step field-14 blobs), Antigravity Desktop Integrated Development Environment (IDE) encrypted `.pb` files, unpersisted server-only thinking text, cloud-only sessions, and exact offline cross-vendor token counts | Signed or encrypted with vendor-private server keys, never written in plaintext locally, or governed by closed remote tokenizers | Strips cryptographic signatures on all sixteen cross-vendor routes and inside `--canonical-only` bundles (reporting stripped counts); preserves same-vendor raw signatures only in explicitly flagged hybrid `.rehitch` archives on bare `A -> A` moves; leaves encrypted IDE `.pb` files and cloud stores outside offline local conversion; estimates tokens with a calibrated offline heuristic |

### 2. Native Storage Layouts and Harness Quirks

| Dimension | Claude Code (`claude`) | OpenAI Codex (`codex`) | Google Antigravity (`antigravity`) | OpenCode (`opencode`) |
| --- | --- | --- | --- | --- |
| Transcript store layout | Append-only JSONL under `~/.claude/projects/<project-slug>/<uuid>.jsonl` linked by `uuid` and `parentUuid` | Dual `legacy` and ordinal-checked `paginated` JSONL rollouts under `~/.codex/sessions/YYYY/MM/DD/` | Per-conversation WAL SQLite `.db` files with protobuf `steps` under `~/.gemini/antigravity-cli/conversations/`, indexed by `conversation_summaries.db`, plus sibling Jetski `transcript.jsonl` discovery | Shared SQLite database (`opencode.db`) spanning v1 and v2 (`session_v2`, `session_message`) tables; safe writes emit v2 `SessionTransfer.Data` JSON bundles imported through the `opencode` CLI |
| Turn graph and compaction | Parent-linked directed acyclic graph with abandoned retry branches, `compact_boundary` logical back-edges, `isCompactSummary` user records, and `/compact` local-command wrappers | Sequential rollout records (`event_msg`, `response_item`, `turn_context`, `update_plan`) plus native `compacted` checkpoints | Integer `step_type` protobuf rows (`14` user input, `15` planner, `132` tool result, `23` `CHECKPOINT` compaction carrying `<summary>` text and manual/auto flag) preceded by `/compact` trigger steps | Structured message and part records with native compaction parts; `opencode.db` opens strictly read-only (`?mode=ro`) with per-session byte and record bounds |
| Subagents and artifacts | Sidecar `subagents/agent-*.jsonl` files, `todos/*.json` checklists, and `~/.claude/plans/*.md` plan files | Sibling subagent rollout streams linked by parent ID and `update_plan` checklists | Session-scoped Markdown under `~/.gemini/antigravity/brain/<id>/` (`implementation_plan.md`, `task.md`, `walkthrough.md`, falling back to newest `.resolved*` snapshots) | Child rows linked via `parentID` inside `opencode.db` and `SessionTransfer.Data` bundles |
| Native memory model | Per-project directory `~/.claude/projects/<slug>/memory/` holding auto-loaded `MEMORY.md` (bounded to 200 lines / 24 KB) plus topic `.md` files with YAML frontmatter (top-level or nested `metadata.type`) | Single global `~/.codex/memories/MEMORY.md` shared across all projects | Global read-only `~/.gemini/antigravity/knowledge/*` items matched by workspace URI, plus session-scoped `brain/<id>/imported_memories.md` | No dedicated native project memory file; memories travel inline inside transferred sessions |
| Attachments and reasoning | Inline base64 image blocks in user messages and `tool_result`; signed `thinking` blocks (often zero visible thinking text plus long signatures) and `[reasoning_extraction]` refusal on foreign prose reasoning | Inline image content blocks; encrypted `encrypted_content` blobs alongside optional readable summaries | Text-only protobuf steps paired with confined `brain/<id>/attachments/` files and `[rehitch-attachment ...]` markers; opaque planner `field 14` binary signatures | Inline media parts inside `SessionTransfer.Data` JSON bundles; provider-specific reasoning parts |
| Version guard and concurrency | Cross-OS forward project slugging (`D--...` on Windows, `-...` on Linux and macOS) | Standard JSONL rollout writes | Release-family guard accepts `agy` `1.1.x`, `1.4.x`, `1.5.x`, and `1.6.x` (`--allow-untested-cli` overrides; probes set `AGY_CLI_DISABLE_AUTO_UPDATE=true`); updates `conversation_summaries.db` via in-place `BEGIN IMMEDIATE` WAL transactions while `agy.exe` stays open | Release-family guard accepts `opencode` `2.0.x` (`--allow-untested-cli` overrides); supports offline `--output-bundle` when the CLI is absent |

### 3. Runtime Behavior Across Transfer Scenarios

`rehitch` resolves seven recurring operational scenarios deterministically without network access:

- **Single-hop, return-hop, and multi-hop chains (`A -> B`, `A -> B -> A`, `A -> B -> C -> D -> A`):** Every read unwraps existing `<rehitch-origin>` and `<rehitch-event>` blocks and decodes `rehitch__<source>__<tool>` identifiers back to canonical events before re-emitting for the new target. Returning to `A` after zero edits or after real edits in `B` yields one flat `<rehitch-origin v="1">` hop list with zero nested tags, restores native `A` tool names for work authored in `A`, retains single-level `rehitch__B__*` prefixes for work authored in `B`, preserves pre-switch and post-switch model attribution plus `gitBranch`, and prevents duplicate memories or artifacts. Branched Claude `uuid` trees drop abandoned sibling branches, and crash-truncated trailing JSONL lines, UTF-8 byte-order marks, and Windows carriage-return line endings normalize safely on read.
- **Tool calls, errors, and giant single-turn outputs:** Tool invocations replay natively without pairwise translation tables. Foreign tools take `rehitch__<source>__<tool>` bounded to 64 API-safe characters; names needing sanitization or length truncation append a 6-character SHA-256 digest and prefix the output with `[rehitch-tool-meta: <base64url>]` so later reads restore the exact original name and harness. Error states (`is_error`) survive intact, and single-turn tool outputs that exceed the target budget archive verbatim to local Markdown while keeping a bounded middle-truncated excerpt inline.
- **Interrupted turns (`--exclude-current-turn`) and `/compact` wrappers:** Passing `--exclude-current-turn` trims an in-flight `/rehitch` prompt at the tail. On every transfer, trailing unfinished `tool_use` calls lacking a `tool_result` or unanswered trailing user prompts trim back to the last settled conversational turn with an explicit `InterruptedTurnEvent` warning advising the target assistant to inspect repository state. Pure native compaction trigger records (Claude `<command-name>/compact</command-name>` and `<local-command-stdout>` wrappers, and Antigravity `step_type = 14` `/compact` steps) filter cleanly without triggering false dangling-turn warnings.
- **CLI version guards, WAL concurrency, and transactional rollback:** Release-family guards accept patch updates within tested minor series (`agy` `1.1.x`, `1.4.x`, `1.5.x`, `1.6.x`; `opencode` `2.0.x`) and fail closed with zero disk writes on untested minor or major jumps unless `--allow-untested-cli` is supplied. Antigravity updates `conversation_summaries.db` inside WAL-safe `BEGIN IMMEDIATE` SQLite transactions so Windows transfers run while `agy.exe` holds `-wal` open, and `FileTransactionJournal` rolls back every created file, backup, and SQLite row whenever write or read-back parity fails.
- **Workspace memories without and with `--sync-memories`:** Native `MEMORY.md` files are untouched by default while conversation memory snapshots still travel inline.

| Target harness | Default transfer (without `--sync-memories`) | Transfer with `--sync-memories` |
| --- | --- | --- |
| Claude Code | Leaves `~/.claude/projects/<slug>/memory/MEMORY.md` byte-identical; carries workspace memories inline as `<rehitch-event kind="memory_snapshot">` blocks | Writes plain readable Markdown inside `<!-- rehitch:begin source=... -->` and `<!-- rehitch:end -->` in per-project `MEMORY.md`, keeping user notes intact, enforcing Unix line-feed endings, staying within 195 lines and 24 KB, and deduplicating identical bodies across multi-hop returns |
| OpenAI Codex | Leaves `~/.codex/memories/MEMORY.md` untouched; carries workspace-matched memories inline | Updates only the matching `cwd="..."` fenced block inside `~/.codex/memories/MEMORY.md`, leaving notes for unrelated repositories untouched and deduplicating repeated bodies |
| Google Antigravity | Never modifies global `~/.gemini/antigravity/knowledge/*`; writes session-scoped `brain/<new-id>/imported_memories.md` alongside inline context | Same isolated session-scoped `brain/<new-id>/imported_memories.md` file; global `knowledge/*` stays strictly read-only |
| OpenCode | Carries memories inline inside the transferred session timeline | Carries memories inline inside the transferred session timeline (OpenCode uses no separate project `MEMORY.md` file) |

- **Context windows, three-tier compaction fitting, and offline token estimation:** Default target budgets are `160,000` tokens for Claude Code, Antigravity, and OpenCode, and `220,000` tokens for Codex, leaving 20% headroom below standard 200k and 272k windows. Explicit `[1m]` model suffixes on Claude and OpenCode and `gemini-` models on OpenCode uplift automatically to `800,000` tokens; Antigravity remains at `160,000` by default because users can resume with either 200k or 1M models inside the same workspace, and any caller can override with `--max-tokens`. Token counts come from a zero-dependency content-only offline estimator that scores model-visible text using Byte-Pair Encoding patterns (excluding internal provenance fields) and sizes PNG, JPEG, GIF, and WebP images from raster header pixel dimensions clamped to `[256, 1600]` tokens instead of inflated base64 byte lengths.

| Context-window tier | Condition | How `rehitch` handles it | Archive file written? |
| --- | --- | --- | --- |
| Direct pass-through | Total estimated tokens fit `max_tokens` | Transfers the complete canonical timeline verbatim with native compactions intact | No |
| Tier 1: Native multi-compaction replay (`claude` or `opencode`) | Cumulative file exceeds `max_tokens` (even > 1M total), while active tokens from the latest `CompactionEvent` onward fit `max_tokens` | Passes the entire multi-compaction timeline straight through natively so the target harness slices at its latest compaction boundary | No |
| Tier 2: Pre-boundary archival (`codex` or `antigravity`) | Total tokens exceed `max_tokens`, while Turn 0 + pinned memories and artifacts + latest native compaction summary + active post-compaction slice fit `max_tokens` | Archives pre-boundary history to local Markdown and preserves Turn 0, pinned memories and artifacts, the source harness's latest LLM compaction summary with the archive path, and the full active slice | Yes |
| Tier 3: Active-window overflow | Active turns alone (or an uncompacted huge session) exceed `max_tokens` | Archives the complete unfitted transcript to local Markdown, retains Turn 0, pinned memories, latest artifacts per kind, middle state switches, a compaction summary combining any prior LLM summary with the archive path, and newest turns up to 65% of budget | Yes |
| Single-turn payload bounding | Kept turns still exceed `max_tokens` due to one oversized tool dump or message | Archives the full transcript verbatim and middle-truncates the oversized payload inline proportionally to its estimated characters-per-token density | Yes |

- **Offline cross-machine `.rehitch` bundles (`export` and `import`), workspace remapping, and archive hardening:** Moving sessions across machines or operating systems uses deterministic ZIP archives verified before any local store is modified.

| Bundle scenario | How `rehitch` handles it | Security and workspace guards |
| --- | --- | --- |
| Hybrid export (default `rehitch export`) | Writes `manifest.json` (schema `1`, source OS, source workspace, credential-scrubbed `git` remote and branch hints, `includes_opaque_signatures` flag, per-entry SHA-256 digests), `canonical.json`, and raw `native/` files | Scrubs embedded credentials from `git remote` URLs; falls back cleanly to canonical mode when `--exclude-current-turn` trims trailing turns, when a subagent file has a name no bundle can carry, when an Antigravity or OpenCode session has child sessions, or when packing IDE-only Jetski transcripts |
| Shareable export (`--canonical-only`, optional `--no-memories`) | Omits `native/` completely and packages only `manifest.json` and `canonical.json` | Guarantees zero cryptographic thinking signatures (`includes_opaque_signatures: false`) and zero workspace memory snapshots inside the archive |
| Bare same-harness import (`A -> bundle -> A`, default `--mode auto` or `--mode native`) | Restores raw `native/` files through `INativeSessionPacker` across all four harnesses, rewriting session IDs (unless `--preserve-id`), workspace paths, Claude project slugs, and Antigravity `file://` URIs while preserving native fidelity (`thinking.signature`, `encrypted_content`, `step_type = 23`, subagents, plans, todos, brain files) | Validates raw ZIP central-directory `orig_filename` and normalized `filename` against Zip-Slip (file and directory entries, Windows backslashes and drive colons, null-byte smuggling), holds every recorded file name to the same rule, refuses a `--preserve-id` outside the harness's own form, refuses symlink entries, caps entry counts (`10,000`) and streaming decompressed bytes, rejects unmanifested files, verifies per-entry SHA-256 digests, and rolls back if read-back or remapped `cwd` parity fails |
| Cross-harness import (`A -> bundle -> B` or `--mode canonical`) | Passes `canonical.json` straight into `TransferService.transfer_loaded_session` | Strips all cryptographic signatures across vendor boundaries and applies Claude reasoning omission, `--sync-memories`, and window fitting; refuses `--preserve-id`, which needs the raw files |
| Missing workspace on Machine 2 | Raises `WorkspaceResolutionError` carrying source path, source OS, and sanitized git hints when `source_cwd` is absent or a Windows network path and `--cwd` is omitted, or when an explicit `--cwd` directory does not exist and `--create-cwd` is omitted | Writes zero target files; prompts interactively in a terminal when `--cwd` is omitted; `--create-cwd --dry-run` validates without creating the missing folder |

### 4. Wire Grammar and Terminology

| Term or marker | Meaning and role in `rehitch` |
| --- | --- |
| Canonical Timeline | Ordered sequence of immutable domain events across ten kinds: `user_message`, `assistant_message`, `tool_exchange`, `reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `compaction`, and `interrupted_turn` |
| `<rehitch-origin v="1" meta="...">` | Single Turn-0 header storing the flat base64url JSON `OriginStamp` chain (harnesses, session IDs, models, workspaces, timestamps) plus concise model guidance |
| `<rehitch-event v="1" kind="..." meta="...">` | Inline wrapper carrying one non-native event at its exact `turn_index`, pairing escaped readable text with canonical base64url JSON metadata for lossless unwrapping |
| `rehitch__<source>__<tool>` | Deterministic cross-harness tool name preserving the tool's original harness without pairwise translation tables; unwraps cleanly when returning to `<source>` |
| `[rehitch-tool-meta: <base64url>]` | Optional first-line output header emitted only when a foreign tool name exceeded 64 characters or needed sanitization, preserving the exact original identifier |
| `[rehitch-attachment ...]` | Step marker linking an Antigravity text step to a decoded binary file stored strictly under `brain/<session_id>/attachments/`, verified against symlinks and path traversal |
| `<!-- rehitch:begin ... -->` / `<!-- rehitch:end -->` | Managed Markdown memory fence isolating synced cross-harness notes inside `MEMORY.md` so re-syncs replace in place without touching user-authored notes |
| `<!-- managed-by: rehitch-skill-v1 -->` | Ownership sentinel written inside `/rehitch` `SKILL.md` files by `rehitch init`, guaranteeing installs and uninstalls never overwrite or delete unmanaged user skills |
| `.rehitch` Portable Bundle | Deterministic SHA-256 verified ZIP archive carrying `manifest.json`, `canonical.json`, and optional `native/` files for offline cross-machine session moves |
| Bare Native Restore (`--mode native`) | Same-harness cross-machine import (`A -> bundle -> A`) that unpacks raw native files while remapping session IDs, workspace paths, project slugs, and URIs under read-back verification |
| Workspace Remapping (`--cwd` / `--create-cwd`) | Explicit binding of an imported session to Machine 2's local folder, refusing absent or network source workspaces and absent explicit `--cwd` paths unless created or bound cleanly |
| Settled Turn Boundary | Last complete user-and-assistant exchange with zero dangling prompts or unclosed `tool_use` calls |
| Active Window | Estimated model-visible tokens from the latest `CompactionEvent` onward, distinct from total cumulative file tokens across prior compacted epochs |
| Overflow Archive | Local UTF-8 Markdown file under `<REHITCH_DATA_HOME>/archives/<id>-overflow.md` storing the full un-truncated transcript whenever Tier 2, Tier 3, or oversized-turn fitting fires |
| `FileTransactionJournal` | Atomic write journal recording exclusive creates, backup-protected replacements, and SQLite row-level cleanup callbacks so any write or read-back failure reverts cleanly |
| Read-Back Parity | Mandatory post-write pass that reads the written target back through the target adapter and verifies turn, tool, compaction, workspace, and provenance counts before committing |
| Release-Family Guard | Compatibility check accepting patch releases within tested `major.minor.x` CLI families (`agy` `1.1.x`, `1.4.x`, `1.5.x`, `1.6.x`; `opencode` `2.0.x`) while refusing untested minor or major jumps unless `--allow-untested-cli` is passed |
| Metadata Catalog | Incremental SQLite index at `<REHITCH_DATA_HOME>/catalog.db` keyed by `(mtime_ns, byte_size)` storing titles, IDs, counts, and paths with zero conversation bodies |

### 5. Empirical Findings, Live-Testing Lessons, and Known Limitations

Empirical research on mid-trajectory coding-agent handoffs clarifies both why session history matters and where full replay has trade-offs. KC and Budathoki (*Handoff Debt*, `arXiv:2606.02875`) report that context-bearing handoffs cut median successor agent events by 20% to 59% and prompt tokens by 42% to 63% relative to repository-only takeovers. Ganz et al. (*The Handoff Tax*, AWS Agentic AI, `arXiv:2608.24358`) measure directional asymmetry across 58,000 SWE-bench runs. Preserving full trajectories improves strong-to-weak model downshifts, whereas weak-to-strong rescue escalations can perform better when noisy low-capability traces are compacted.

Live cross-harness validation on Windows against real Claude Code (`2.1.x`) and Antigravity (`1.5.x` and `1.6.2`) binaries establishes five runtime safeguards inside this package:

- **Default Claude reasoning omission:** Strips third-party reasoning summaries by default on Claude targets so resumed sessions do not trip Anthropic's `[reasoning_extraction]` safeguard (see [0012. Omit reasoning summaries by default when targeting Claude](docs/decisions/0012-omit-reasoning-summaries-by-default-when-targeting-claude.md)).
- **Concurrent Antigravity WAL upserts and brain attachments:** Replaces whole-file summary swaps with in-place SQLite WAL transactions, populated `raw_summary` protobuf metadata, and confined brain binary attachments (see [0011. Support agy 1.5.31 schema, WAL-safe summary upsert, and brain attachments](docs/decisions/0011-support-agy-1-5-31-wal-upsert-and-brain-attachments.md)).
- **Native Antigravity compaction mapping:** Reads and writes `step_type = 23` `CHECKPOINT` protobuf rows and filters `/compact` trigger steps (see [0013. Map native Antigravity CHECKPOINT protobuf steps](docs/decisions/0013-map-native-antigravity-checkpoint-steps.md)).
- **Minor release-family CLI guards and auto-update suppression:** Accepts patch updates within tested minor series (`agy` `1.1.x`, `1.4.x`, `1.5.x`, `1.6.x`; `opencode` `2.0.x`) and sets `AGY_CLI_DISABLE_AUTO_UPDATE=true` during version probes so routine CLI auto-updates do not break transfers while untested minor or major jumps still fail safely (see [0014. Match Antigravity CLI compatibility by tested minor release families](docs/decisions/0014-match-antigravity-cli-by-minor-release-family.md)).
- **Hardened offline `.rehitch` cross-machine bundles:** Verified live on Windows across bare same-harness workspace remaps (`claude -> claude` and `agy 1.6.2 -> agy 1.6.2`), zero-leak cross-harness imports (`claude <-> agy 1.6.2`), 1-byte SHA-256 tamper rejection, raw ZIP central-directory `orig_filename` traversal validation, and explicit missing-`--cwd` refusal unless `--create-cwd` is supplied (see [0016. Package cross-machine sessions in hybrid portable bundles](docs/decisions/0016-package-cross-machine-sessions-in-hybrid-portable-bundles.md)).

Known limitations remain explicit so users and contributors know exact boundaries:

- **Offline-only verification for Codex and OpenCode so far:** Claude Code and Antigravity adapters are live-validated against installed binaries, whereas Codex and OpenCode adapters rest on offline synthetic fixtures and documented schemas until live CLI testing runs on a machine with those binaries installed.
- **Codex sidebar registration (`state_5.sqlite`):** `rehitch` writes standard Codex rollout JSONL files resumable via `codex resume <id>`, and does not yet register rows into Codex's `state_5.sqlite` or `session_index.jsonl` sidebar indexes used by newer Codex desktop and CLI pickers.
- **Antigravity synthesized-checkpoint prompt slicing:** Native `step_type = 23` `CHECKPOINT` steps read and write cleanly, while oversized multi-compacted sessions targeting Antigravity remain on Tier 2 archival until live `agy` prompt-token slicing at synthesized checkpoints is measured.
- **Antigravity Desktop IDE `.pb` files:** Encrypted Desktop IDE trajectory files cannot be read offline from disk; Antigravity support covers Antigravity CLI SQLite databases and sibling Jetski `transcript.jsonl` stores.
- **Offline token estimation variance:** Whole-session estimates for English prose, code, and JSON sit within `-3.3%` to `+6.2%` of OpenAI `o200k_base` and `cl100k_base` tokenizers (see [0010. Estimate context tokens with a content-only offline heuristic](docs/decisions/0010-estimate-tokens-with-content-only-offline-heuristic.md)), whereas non-Latin scripts vary more widely across vendor vocabularies and non-raster binary attachments use a fixed 512-token fallback.
- **Offline local-only scope and open community extensions:** Hosted cloud sync stays outside scope; offline cross-machine moves run via self-contained `.rehitch` archives (`rehitch export` and `rehitch import`) with explicit workspace remapping. Optional capabilities such as direction-aware compact escalation modes, direct SSH transport on top of `.rehitch` archives, turn-level branching, incremental delta handoffs, MCP server exposure, ATIF export, and automated secret redaction remain open future extensions.

---

## Core Architectural Pillars

`rehitch` keeps Keel's Dependency Rule, inner layers never depending on outer ones, and four load-bearing decisions shape the package; [the map](docs/ARCHITECTURE.md) has the detail.

1. **One canonical XML provenance grammar.** Non-native events travel inline under `<rehitch-origin>` and `<rehitch-event>` envelopes while foreign tools adopt deterministic `rehitch__<source_harness>__<tool>` identifiers, preventing wrapper nesting and prefix stacking across multi-hop chains (see [0002. Preserve non-portable events inline under one XML grammar](docs/decisions/0002-preserve-non-portable-events-inline-under-one-xml-grammar.md)).
2. **Settled turn-boundary normalization.** Unfinished trailing tool calls, dangling user prompts, and active `/rehitch` turns trim back to the last settled conversational pair with an explicit `InterruptedTurnEvent` notice (see [0003. Cut transfers at the last settled turn boundary](docs/decisions/0003-cut-transfers-at-the-last-settled-turn-boundary.md)).
3. **Three-tier active-window compaction fitting.** Multi-compacted sessions whose active slice fits a compaction-aware target pass through natively with zero archive dump, non-replay targets keep the source harness's latest LLM compaction summary, and true active-window overflows archive verbatim to local Markdown offline (see [0008. Fit active compaction windows and bound OpenCode reads per session](docs/decisions/0008-fit-active-compaction-windows-and-bound-opencode-per-session.md) and [0009. Default Antigravity context budget to 160k tokens](docs/decisions/0009-default-antigravity-budget-to-160k-safe-window.md)).
4. **Transactional writes with read-back parity and safe CLI boundaries.** Every local transfer and cross-machine `.rehitch` import writes through `FileTransactionJournal`, reads OpenCode databases strictly read-only while importing via the public CLI, updates Antigravity summaries via WAL-safe transactions, verifies per-entry SHA-256 digests on portable archives, and rolls back every created file, backup, and row on verification mismatch (see [0005. Import OpenCode bundles via public CLI and never write private SQLite tables](docs/decisions/0005-import-opencode-via-public-cli-not-direct-sqlite.md) and [0016. Package cross-machine sessions in hybrid portable bundles](docs/decisions/0016-package-cross-machine-sessions-in-hybrid-portable-bundles.md)).

---

## Project Structure

```text
rehitch/
├── src/
│   └── rehitch/                # The installable package
│       ├── core/               # Frozen RehitchConfig, namespaced logging, fault-isolated plugin discovery
│       ├── domain/             # Exceptions, port Protocols, immutable Pydantic domain schemas
│       ├── services/           # Provenance XML codec, turn-boundary trimmer, window fitter, catalog, transfer, bundles
│       ├── adapters/           # 3-OS atomic filesystem, four harness adapters, portable bundles, registry, SQLite catalog, skills
│       └── facade/             # Guarded RehitchEngineBuilder, RehitchEngine SDK, outbound translators, CLI
│
├── docs/                       # Technical documentation (the annotated map lives at docs/ARCHITECTURE.md)
├── edition/                    # Overlay workflow for cut public editions
├── scripts/                    # Tracked repository tooling (the docs audit, the edition tool)
├── tests/                      # Offline test suite mirroring src/, plus linguist-generated synthetic fixtures
├── AGENTS.md                   # Agent entry point and the documentation index
├── NOTICE                      # Clean-room format reference attributions
├── STATE.md                    # Living project state
└── pyproject.toml              # PEP 621 metadata, hatchling build backend, ruff, mypy, import-linter, pytest
```

---

## Key Features

- **Sixteen local conversion routes:** Bidirectional local transfer across `claude`, `codex`, `antigravity`, and `opencode` with cryptographic reasoning signatures stripped on every route and foreign reasoning summaries omitted by default on Claude targets.
- **Offline cross-machine `.rehitch` bundles (`export`, `inspect`, and `import`):** Packages any session into a SHA-256 verified hybrid ZIP archive carrying both `canonical.json` (for cross-harness imports on Machine 2) and raw native files (for bare same-harness moves with workspace path, Claude project slug, and `file://` URI remapping), credential-scrubbed git hints, missing-workspace and missing-`--cwd` refusal with interactive terminal recovery, and Zip-Slip, symlink, and Zip-Bomb guards.
- **Idempotent multi-hop chains:** Full unwrap and re-emit across every two-hop chain and four-harness ring with zero wrapper nesting, zero double-prefixed tools, and zero duplicate memories or artifacts.
- **Native Antigravity `1.5.x` / `1.6.x` and OpenCode `2.0.x` fidelity:** Concurrent SQLite WAL summary upserts with `raw_summary` protobuf metadata, native `step_type = 23` `CHECKPOINT` compactions, confined brain PNG round-trips, and read-only OpenCode SQLite parsing paired with validated v2 `SessionTransfer.Data` bundles.
- **Cross-platform path and URI codecs:** Deterministic Linux, macOS, and Windows store resolution, forward Claude project slugging, and RFC `file://` URI round-tripping with zero Unix-only standard-library imports.
- **Offline active-window fitting and content-only token sizing:** Three-tier compaction handling, local Markdown overflow archival, giant single-turn output bounding, and vision raster-header token estimation with zero external dependencies or network traffic.
- **Incremental SQLite session catalog:** Indexes session metadata by `(mtime_ns, byte_size)` without storing conversation bodies, supporting unordered multi-token search across titles, IDs, and workspace paths.
- **Managed `/rehitch` skill installer:** Installs and removes sentinel-guarded `SKILL.md` commands across all four harness configuration directories via `rehitch init` without altering unmanaged user files.
- **Guarded SDK and interactive CLI:** Synchronous `RehitchEngineBuilder` and `RehitchEngine` library surface paired with an interactive terminal session picker (`rehitch`) and scriptable `--json` subcommands.

---

## Getting Started

### 1. Local Development (Python)

Ensure you have Python 3.14+ installed. From this arrow's directory:

```bash
# Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows use: .venv\Scripts\activate

# Install the package in editable mode with its development tooling
pip install -e .
pip install --group dev

# Run the test, lint, import-contract, and type-check suite
pytest
ruff check . && lint-imports
mypy src tests
```

### 2. Command-Line Usage

```bash
# Launch the interactive session picker (prioritizes the current working directory)
rehitch

# Inspect detected harnesses, CLI versions, and resolved OS store paths
rehitch providers --json

# List recent local sessions and inspect structure without printing raw bodies
rehitch list --limit 25
rehitch inspect <session-id-or-path>

# Transfer a session with boundary trimming, memory sync, and read-back verification
rehitch transfer <session-id-or-path> --to codex --exclude-current-turn --sync-memories

# Export a portable cross-machine .rehitch archive (hybrid by default, or --canonical-only)
rehitch export <session-id-or-path> -o session.rehitch
rehitch export --latest --canonical-only --no-memories -o shareable.rehitch

# Inspect and import a .rehitch archive on another machine (same harness bare or --to another harness)
rehitch inspect session.rehitch
rehitch import session.rehitch --inspect --json
rehitch import session.rehitch --cwd /path/to/repo-on-machine-2 --sync-memories
rehitch import session.rehitch --cwd /path/to/new-folder --create-cwd
rehitch import session.rehitch --to antigravity --cwd /path/to/repo-on-machine-2

# Common transfer overrides (dry-run, token budget, reasoning policy, CLI guard, OpenCode bundle, source caps)
rehitch transfer <id> --to claude --dry-run --json
rehitch transfer <id> --to antigravity --max-tokens 800000 --allow-untested-cli
rehitch transfer <id> --to claude --include-reasoning
rehitch transfer <id> --to codex --omit-reasoning
rehitch transfer <id> --to opencode --output-bundle ./session-bundle.json
rehitch transfer <id> --to claude --max-source-bytes 536870912 --max-records 200000

# Refresh and query the local SQLite metadata catalog
rehitch catalog refresh
rehitch catalog search "auth lock" --include-paths

# Install or uninstall managed /rehitch SKILL.md commands across all four harnesses
rehitch init
rehitch init --uninstall
```

Environment variable overrides for local stores:

| Variable | Overrides |
| --- | --- |
| `REHITCH_DATA_HOME` | SQLite catalog, overflow archives, and staged OpenCode bundles |
| `CLAUDE_CONFIG_DIR` | Claude Code configuration root (`~/.claude` default) |
| `CODEX_HOME` | OpenAI Codex rollout and memory root (`~/.codex` default) |
| `ANTIGRAVITY_CLI_HOME` | Google Antigravity CLI SQLite conversations directory |
| `ANTIGRAVITY_HOME` | Google Antigravity brain and knowledge directory |
| `OPENCODE_DB_PATH` | OpenCode local SQLite database file |
| `OPENCODE_CONFIG_DIR` | OpenCode configuration and skills directory |

### 3. Programmatic Usage

```python
from rehitch import RehitchEngineBuilder

engine = RehitchEngineBuilder().build()

# Convert directly between local harnesses
report = engine.transfer("11111111-1111-4111-8111-111111111111", "codex", dry_run=True)
print(report.target_harness, report.resume_command)

# Export, inspect, and import portable cross-machine .rehitch archives
exported = engine.export_session("11111111-1111-4111-8111-111111111111", "session.rehitch")
manifest = engine.inspect_bundle(exported.bundle_path)
imported = engine.import_bundle(exported.bundle_path, cwd_override="/path/to/repo-on-machine-2")
print(manifest.mode, imported.applied_mode, imported.resume_command)
```

### 4. Replacing a Built-In Harness Adapter

A plugin replaces the built-in adapter of one supported harness. Expose an `IHarnessAdapter` implementation (class or zero-argument factory) whose `harness_id()` returns `claude`, `codex`, `antigravity`, or `opencode` under the `rehitch.harnesses` entry-point group:

```toml
[project.entry-points."rehitch.harnesses"]
codex = "my_package.adapters:MyCodexAdapter"
```

A plugin with any other id is skipped with a logged warning, because the domain schemas, the `rehitch__<source>__<tool>` names, and the CLI options accept those four ids alone.

### 5. Testing and Live Validation Components

Verification runs across four complementary layers so offline determinism and real-world harness compatibility are checked separately (full workshop documentation-audit commands live in [the agent guide](AGENTS.md)).

| Testing component | What it verifies | How to run it |
| --- | --- | --- |
| Offline unit, adapter, and multi-hop suites (`tests/src/rehitch/` and `tests/fixtures/`) | All sixteen single-hop routes, all 64 two-hop chains, four-harness ring, portable `.rehitch` export/import across all four harnesses, Zip-Slip/symlink/Zip-Bomb/SHA-256 tamper rejection, credential-scrubbed git hints, missing-workspace and missing-`--cwd` refusal, signature redaction, WAL upserts, `step_type = 23` checkpoints, brain attachments, memory fences, rollback drills, and zero Unix-only standard-library imports; runs under `pytest-socket` blocking non-loopback traffic with hand-written port fakes and zero module patching | `pytest` |
| Derandomized Hypothesis property suites | Provenance XML round-trips without nesting, tool-prefix stability, settled turn boundaries, Linux, macOS, and Windows `file://` URI round-trips, provenance-invariant token estimation, unsafe ZIP archive path rejection (including raw central-directory backslashes and null-byte smuggling), and lossless transfer and bundle facade translation (see [0035. Test stated invariants with derandomized properties](docs/inherited/0035-test-stated-invariants-with-derandomized-properties.md)) | Included in `pytest` |
| Static, architecture, documentation, and packaging gates | Ruff lint and credential advisory (`S105`, `S106`), `import-linter` Dependency Rule enforcement, strict `mypy`, wheel and sdist build check, documentation and docstring audit plus planted-defect selftests, and cross-OS Continuous Integration on Linux, macOS, and Windows | `ruff check . && ruff check --select S105,S106 . && lint-imports && mypy src tests` (plus audit commands in [the agent guide](AGENTS.md)) |
| Live host validation prompt suite | Four harness-agnostic, OS-adaptive prompts for real installed CLIs on Windows, macOS, and Linux: Prompt 1 full end-to-end scorecard, Prompt 2 read-only schema-drift and compaction capture probe, Prompt 3 controlled A/B refusal ablation, and Prompt 4 two-stage scoped sandbox cleanup | Paste the target prompt from [the live validation prompt suite](docs/LIVE-VALIDATION.md) into any installed coding harness inside an empty throwaway folder |

---

## Conventions

The project's conventions live in the rulebook, [docs/CONVENTIONS.md](docs/CONVENTIONS.md) and the documents it names. It holds the documentation system (a vendor-neutral [AGENTS.md](AGENTS.md) as the agent entry point and the single index of every document, [STATE.md](STATE.md) as the living project state, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the current map, and immutable decision records under [docs/decisions/](docs/decisions/) as the reasoning behind every settled choice), the docstring convention in its code-level section, and the rules for living documents, the rules for records and the prose law in the documents it names. Those files are normative and must not be modified; the rationale behind the system itself is recorded in the style's founding decision record, 0001.

The rulebook is owned at the style level. A project built from this template never changes it locally, and an improvement discovered while refactoring against the template is not kept as a private advantage; the project's `UPSTREAM.md` carries it back to the template as [AGENTS.md](AGENTS.md) describes, where it is verified and, if it holds, adopted for every project that follows the style.

---

## License

This work is under an [MIT](https://choosealicense.com/licenses/mit/) License.
