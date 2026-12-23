# Rehitch

![CI](https://github.com/AliKHaliliT/Rehitch/actions/workflows/ci.yml/badge.svg) ![Python 3.14+](https://img.shields.io/badge/python-3.14%2B-3776AB) ![License: MIT](https://img.shields.io/badge/license-MIT-green) ![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-informational)

An open-source empirical inquiry and local session converter investigating provenance-preserving portability across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode, paired with the [rehitch](arrows/rehitch/README.md) Python package and command-line interface (CLI) arrow that supports both local transfers and offline cross-machine `.rehitch` archives.

Built from [Quiver](https://github.com/AliKHaliliT/My-Styles/tree/main/Quiver), the host template of the My-Styles family. The root inquiry layer holds the aim, four numbered format and fidelity questions, the bibliography, and the immutable claim ledger, while [the rehitch package arrow](arrows/rehitch/README.md) carries the Keel-style implementation under its own gate and conventions. Local session stores and offline `.rehitch` archive files across Linux, macOS, and Windows are in scope; hosted cloud services and remote session stores stay outside this inquiry.

## The Philosophy: Why Does This Exist?

Developers regularly work across more than one local AI coding harness in a single project, switching tools when a session hits a usage cap, when one model handles planning better than another, when moving a session onto a second machine, or when shifting between a terminal loop and an editor-backed workflow [stackoverflow2026]. Moving that work across harnesses or hosts forces an awkward choice today. Starting fresh drops accumulated file discoveries, failed hypotheses, and plan state, while ad-hoc transcript dumps or raw file copies flatten structured tool calls, break workspace project slugs, and fail native session resumption.

Rehitch builds on ideas established across the open-source ecosystem, and we thank the authors whose work inspires this project and clarifies what remains open. In particular, `session-migrate` [sessionmigrate2026] demonstrates disciplined clean-room format modeling, bounded transcript readers, and metadata-only cataloging across local stores, while `cli-continues` [clicontinues2026] shows how natural zero-friction cross-CLI continuation feels during terminal work. Examining those projects alongside sibling native converters, hosted archives, first-party `/import` commands, and open agent protocols frames both the inquiry's four questions and the converter's design.

### Prior Art, Inspirations, and Open Technical Gaps

| Approach in the ecosystem | Representative projects | Ideas that inspire Rehitch | Technical trade-offs and open gaps | How Rehitch approaches them |
| --- | --- | --- | --- | --- |
| Read-only briefing and prompt-injection CLIs | `cli-continues` [clicontinues2026] and Markdown handoff scripts | Fast cross-tool continuation workflows and workspace flag forwarding | Do not write native target stores; inject a summarized Turn-0 Markdown prompt into a new chat, dropping replayable tool chains, binary attachments, and native compaction checkpoints | Synthesizes native resumable stores across all sixteen ordered routes with replayable tool exchanges, attachments, and native compactions |
| Native local store converters | `session-migrate` [sessionmigrate2026], `casr` [casr2026], `opal-bridge` [opalbridge2026], `showagent` [showagent2026] | Clean-room format specifications and metadata cataloging (`session-migrate`), atomic backup with read-back verification (`casr`), deep Claude/Codex state mapping (`opal-bridge`), and terminal browsing (`showagent`) | `session-migrate` runs on Linux only, pins Antigravity to exact `1.1.16` and `1.4.12` binaries while `agy` is stopped, and omits Antigravity compactions, images, subagents, memories, and artifacts; `casr` and `showagent` keep Antigravity read-only (`casr` also keeps OpenCode 1.x and 2.x read-only, and `showagent` omits tool calls); `opal-bridge` relies on pairwise two-harness tool tables | Runs on Linux, macOS, and Windows; writes Antigravity `1.5.x` and `1.6.x` concurrently under SQLite write-ahead log (WAL) locks with native `CHECKPOINT` steps and brain Portable Network Graphics (PNG) round-trips; replaces pairwise tables with one self-unwrapping provenance grammar |
| Hosted continuity tools | SpecStory [specstory2026] | Searchable local Markdown history paired with multi-target resume | Documents that it does not synthesize Antigravity CLI stores and relies on hosted cloud accounts for cross-machine workflows | Operates offline on local disk stores with full Antigravity `1.5.x` and `1.6.x` synthesis and self-contained `.rehitch` cross-machine archives requiring zero cloud accounts or network traffic |
| First-party vendor imports | Codex `/import` [openai2026], Claude Code `/import` [anthropic2026], Antigravity migration [google2026], OpenCode 2.0 transfer [opencode2026] | Validated portable bundle schemas such as OpenCode 2.0 `SessionTransfer.Data` | Codex `/import` copies up to 50 recent 30-day chats one way into Codex; Claude `/import` and Antigravity migration copy configs and skills without chat transcripts; OpenCode bundles target OpenCode alone | Provides symmetric bidirectional transfers, multi-hop return chains (`A -> B -> C -> A`), and offline `.rehitch` bundles across all four harnesses |
| Open agent protocols and trajectory schemas | Agent Client Protocol (ACP) [acp2026], Agent Host Protocol (AHP) [ahp2026], Agent Trajectory Interchange Format (ATIF) [atif2026] | Structured event modeling for subagents, multimodal steps, and compaction replacement boundaries (`ATIF`) | ACP leaves disk persistence private to each agent; AHP connects clients to a single host rather than translating local stores; ATIF targets one-way evaluation and training logs that local CLIs do not resume directly | Emits the native local disk formats each CLI resumes today while maintaining one canonical intermediate timeline |

### What Rehitch Contributes

Rehitch pairs an empirical inquiry ledger with a clean-room Python implementation focused on five technical contributions:

- **Traceable format and fidelity claims:** Every storage assumption starts as a numbered question in [the questions register](docs/QUESTIONS.md) and enters [the claim ledger](docs/claims/) only through deterministic offline runs pinned to a host commit of [the rehitch arrow](arrows/rehitch/README.md).
- **Cross-platform native synthesis across four local stores:** Supports Linux, macOS, and Windows across Claude Code, OpenAI Codex, Google Antigravity `1.1.x` / `1.4.x` / `1.5.x` / `1.6.x`, and OpenCode `2.0.x`, including concurrent SQLite WAL summary upserts while `agy` is running, native `step_type = 23` `CHECKPOINT` compactions, and confined brain PNG round-trips.
- **Idempotent multi-hop provenance without pairwise tables:** Encodes non-native events (`subagent_run`, `artifact_snapshot`, `memory_snapshot`, `state_switch`, `reasoning_summary`, `compaction`, `interrupted_turn`) inside one base64url Extensible Markup Language (XML) grammar and prefixes foreign tools deterministically as `rehitch__<source>__<tool>`, preventing wrapper nesting and prefix stacking across multi-hop chains.
- **Offline hybrid `.rehitch` cross-machine bundles:** Packages any session into a deterministic, SHA-256 verified ZIP archive carrying both `canonical.json` and optional raw `native/` files, enabling bare same-harness moves (`A -> bundle -> A`) with workspace path, Claude project slug, and `file://` Uniform Resource Identifier (URI) remapping alongside cross-harness imports (`A -> bundle -> B`) with hardened Zip-Slip, symlink, and Zip-Bomb guards.
- **Provider-safeguard hygiene, offline window fitting, and atomic rollback:** Strips cryptographic signatures on every cross-vendor route, omits foreign prose reasoning summaries by default when targeting Claude Code so resumed sessions avoid server-side refusals, trims unfinished trailing turns, fits oversized contexts offline without Large Language Model (LLM) calls, and rolls back every file and SQLite row on read-back mismatch.

## The Domain: Cross-Harness Local Session Portability

Moving an active coding session across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode, or across two machines with different operating systems and folder paths, crosses four distinct local persistence models alongside hard cryptographic and provider boundaries.

### 1. Field Boundaries: Recoverable, Provider-Restricted, and Cryptographically Impossible

Not every byte associated with a session can cross a vendor boundary. Separating recoverable local records from provider-restricted state and cryptographically sealed payloads establishes an honest engineering scope for the field.

| Boundary class | Session data | Why it lands in this class | How Rehitch handles it |
| --- | --- | --- | --- |
| Recoverable natively or via provenance | User and assistant messages, tool calls and outputs, error flags, turn-graph order, subagent runs, plans, checklists, workspace memories, native compaction summaries, model switches, inline raster images, git branch, and workspace path | Stored in plaintext JavaScript Object Notation Lines (JSONL), SQLite tables, Markdown sidecars, or unencrypted Protocol Buffers (protobuf) steps on local disk | Reconstructed into one canonical timeline and written natively or inside lossless `<rehitch-event>` envelopes |
| Provider-restricted or cold on transfer | Third-party prose reasoning summaries, provider prompt-cache prefixes, live background processes, and open interactive shells | Anthropic's server-side `[reasoning_extraction]` safeguard refuses resumed Claude sessions carrying foreign prose reasoning summaries; prompt caches stay vendor-local; ephemeral operating system (OS) processes do not persist to disk | Omits foreign reasoning summaries by default when targeting Claude (opt-in via `--include-reasoning`) while preserving them on other targets; transfers persisted command outputs only |
| Cryptographically or offline impossible across vendors | Cryptographic reasoning signatures (Claude `thinking.signature`, Codex `encrypted_content`, Antigravity step field-14 blobs), Antigravity Desktop Integrated Development Environment (IDE) encrypted `.pb` trajectories, unpersisted server-only thinking text, cloud-only sessions, and exact cross-vendor token counts | Signed or encrypted with vendor-private keys, never persisted in plaintext on disk, or governed by closed remote tokenizers | Strips cryptographic signatures on all sixteen cross-vendor routes and in `--canonical-only` bundles (reporting exact stripped counts); preserves same-vendor signatures only inside explicitly flagged hybrid `.rehitch` archives on bare `A -> A` moves; leaves encrypted IDE `.pb` files and cloud stores outside offline local scope; estimates tokens with a calibrated offline heuristic |

### 2. Native Storage Models and Harness Quirks

| Dimension | Claude Code [anthropic2026] | OpenAI Codex [openai2026] | Google Antigravity [google2026] [protobuf2026] | OpenCode [opencode2026] [sqlite2026] |
| --- | --- | --- | --- | --- |
| Transcript store layout | Parent-linked JSONL under `~/.claude/projects/<project-slug>/<uuid>.jsonl` | Dual `legacy` and ordinal-checked `paginated` JSONL rollouts under `~/.codex/sessions/YYYY/MM/DD/` | Per-conversation WAL SQLite `.db` files with protobuf `steps` under `~/.gemini/antigravity-cli/conversations/`, indexed by `conversation_summaries.db`, plus sibling Jetski `transcript.jsonl` discovery | Shared SQLite database (`opencode.db`) spanning v1 and v2 tables; safe writes emit validated OpenCode 2.0 `SessionTransfer.Data` JSON bundles imported via the public CLI |
| Turn graph and compaction | Directed acyclic graph via `uuid` and `parentUuid` with abandoned retry branches, `compact_boundary` logical back-edges, `isCompactSummary` user records, and `/compact` local-command wrappers | Sequential `event_msg`, `response_item`, `turn_context`, and `update_plan` entries plus native `compacted` checkpoints | Integer `step_type` protobuf rows (`14` user input, `15` planner, `132` tool result, `23` `CHECKPOINT` compaction carrying `<summary>` text and manual/auto flag) preceded by `/compact` trigger steps | Structured message and part records with native compaction parts; `opencode.db` is read strictly read-only (`?mode=ro`) with per-session byte and record bounds |
| Subagents and artifacts | Sidecar `subagents/agent-*.jsonl` files, `todos/*.json` checklists, and `~/.claude/plans/*.md` plan files | Sibling subagent rollout streams and `update_plan` checklists | Session-scoped Markdown under `~/.gemini/antigravity/brain/<id>/` (`implementation_plan.md`, `task.md`, `walkthrough.md`, falling back to newest `.resolved*` snapshots) | Child sessions linked via `parentID` inside `opencode.db` and v2 transfer bundles |
| Native memory model | Per-project `~/.claude/projects/<slug>/memory/MEMORY.md` (auto-loaded up to 200 lines / 24 KB) plus topic `.md` files with YAML frontmatter (top-level or nested `metadata.type`) | Single global `~/.codex/memories/MEMORY.md` shared across all workspaces | Global read-only `~/.gemini/antigravity/knowledge/*` items matched by workspace URI, plus session-scoped `brain/<id>/imported_memories.md` | No dedicated native project memory file; memories travel inline inside transferred sessions |
| Attachments and reasoning | Inline base64 image blocks in messages and `tool_result`; signed `thinking` blocks and `[reasoning_extraction]` refusal on foreign prose reasoning summaries | Inline image content blocks; encrypted `encrypted_content` reasoning blobs with optional readable summaries | Text-only protobuf steps paired with confined `brain/<id>/attachments/` files and `[rehitch-attachment ...]` markers; opaque planner `field 14` binary signatures | Inline media parts inside `SessionTransfer.Data` bundles; provider-specific reasoning metadata |
| Version guard and concurrency | Forward cross-OS project slugs (`D--...` on Windows, `-...` on Linux and macOS) | Standard JSONL rollout writes | Release-family guard accepts `agy` `1.1.x`, `1.4.x`, `1.5.x`, and `1.6.x` (`--allow-untested-cli` overrides; probes disable auto-update with `AGY_CLI_DISABLE_AUTO_UPDATE=true`); updates `conversation_summaries.db` via in-place `BEGIN IMMEDIATE` WAL transactions while `agy.exe` runs | Release-family guard accepts `opencode` `2.0.x` (`--allow-untested-cli` overrides); supports offline `--output-bundle` export |

### 3. How Transfers Behave Across Workflows

The [rehitch](arrows/rehitch/README.md) package arrow handles seven operational scenarios deterministically and offline:

- **Single-hop, return-hop, and multi-hop chains (`A -> B`, `A -> B -> A`, `A -> B -> C -> D -> A`):** Every read unwraps existing `<rehitch-origin>` and `<rehitch-event>` blocks and decodes `rehitch__<source>__<tool>` identifiers back into canonical domain objects before emitting for the next target. Returning to `A` after zero edits or after real work in `B` produces one flat `<rehitch-origin v="1">` hop list with zero nested wrappers, restores native `A` tool names for actions originally run in `A`, keeps single-level `rehitch__B__*` prefixes for actions run in `B`, preserves pre-switch and post-switch model attribution plus `gitBranch`, and avoids duplicating memories or artifacts. Branched Claude `uuid` histories drop abandoned sibling retries, and crash-truncated trailing JSONL lines, UTF-8 byte-order marks, and Windows carriage-return line endings normalize safely on read.
- **Tool calls, errors, and oversized single-turn outputs:** Tool calls replay natively without pairwise translation tables. Foreign tool names become `rehitch__<source>__<tool>` bounded to 64 API-safe characters; names needing sanitization or length truncation append a 6-character SHA-256 digest and record `[rehitch-tool-meta: <base64url>]` on the first output line so later hops recover the exact original identifier. Error flags (`is_error`) remain intact, and single-turn tool outputs that exceed the target window archive verbatim to local Markdown while leaving a bounded middle-truncated excerpt inline.
- **Interrupted turns and `/compact` command wrappers:** Passing `--exclude-current-turn` removes an active trailing `/rehitch` prompt. On every transfer, unfinished trailing `tool_use` blocks without a `tool_result` or unanswered trailing user prompts trim back to the last settled conversational turn with an explicit `InterruptedTurnEvent` warning advising the resumed agent to check `git status`. Pure native compaction trigger wrappers (Claude `<command-name>/compact</command-name>` and `<local-command-stdout>` records, and Antigravity `step_type = 14` `/compact` steps) filter cleanly without causing false interrupted-turn trims.
- **CLI version guards, WAL concurrency, and transactional rollback:** Release-family guards accept patch updates within tested minor series (`agy` `1.1.x`, `1.4.x`, `1.5.x`, `1.6.x`; `opencode` `2.0.x`) and fail closed with zero disk writes on untested minor or major jumps unless `--allow-untested-cli` is passed. Antigravity summary updates execute inside `BEGIN IMMEDIATE` SQLite WAL transactions so Windows transfers succeed while `agy.exe` holds `-wal` open, and `FileTransactionJournal` reverts every created file, backup, and SQLite row if post-write read-back parity fails.
- **Workspace memories with and without `--sync-memories`:** Each harness scopes native memories differently, so memory file mutation is opt-in while inline conversation context travels by default.

| Target harness | Default transfer (without `--sync-memories`) | Transfer with `--sync-memories` |
| --- | --- | --- |
| Claude Code | Leaves `~/.claude/projects/<slug>/memory/MEMORY.md` untouched (byte-identical); carries workspace memories inline as `<rehitch-event kind="memory_snapshot">` blocks | Writes plain readable Markdown inside `<!-- rehitch:begin source=... -->` and `<!-- rehitch:end -->` in per-project `MEMORY.md`, preserving native notes, enforcing Unix line-feed endings, staying within 195 lines and 24 KB, and deduplicating identical bodies across multi-hop returns |
| OpenAI Codex | Leaves `~/.codex/memories/MEMORY.md` untouched; carries workspace-matched memories inline | Updates only the matching `cwd="..."` fenced block inside `~/.codex/memories/MEMORY.md`, leaving sections for all other repositories untouched and deduplicating repeated bodies |
| Google Antigravity | Never mutates global `~/.gemini/antigravity/knowledge/*`; materializes carried memories into session-scoped `brain/<new-id>/imported_memories.md` and inline step context | Same isolated session-scoped `brain/<new-id>/imported_memories.md` materialization; global `knowledge/*` remains strictly read-only |
| OpenCode | Carries memories inline inside the transferred session timeline | Carries memories inline inside the transferred session timeline (OpenCode has no separate project `MEMORY.md` file) |

- **Long sessions, three-tier active-window fitting, and offline token estimation:** Default target budgets are `160,000` tokens for Claude Code, Antigravity, and OpenCode, and `220,000` tokens for Codex, leaving 20% headroom below standard 200k and 272k context limits. Explicit `[1m]` model suffixes on Claude and OpenCode and `gemini-` models on OpenCode uplift automatically to `800,000` tokens; Antigravity defaults to `160,000` so resumed workspaces stay safe whether the user selects a 200k model or a 1M Gemini model, with `--max-tokens` available for explicit overrides. Token counts come from a zero-dependency content-only estimator that scores model-visible text with Byte-Pair Encoding patterns (ignoring internal provenance metadata) and estimates PNG, JPEG, GIF, and WebP images from raster header pixel dimensions clamped to `[256, 1600]` tokens rather than raw base64 length.

| Context-window tier | When it applies | How Rehitch fits the timeline | Local archive written? |
| --- | --- | --- | --- |
| Direct pass-through | Total estimated tokens fit `max_tokens` | Emits the full canonical timeline verbatim with native compactions intact | No |
| Tier 1: Native multi-compaction replay (`claude` or `opencode`) | Cumulative file exceeds `max_tokens` (even > 1M total), while active tokens after the latest `CompactionEvent` fit `max_tokens` | Passes the full multi-compaction timeline straight through natively because the target slices prompts at its latest compaction boundary | No |
| Tier 2: Pre-boundary archival (`codex` or `antigravity`) | Total tokens exceed `max_tokens`, while Turn 0 + pinned memories and artifacts + latest native compaction summary + active post-compaction slice fit `max_tokens` | Archives pre-boundary epochs to local Markdown and preserves Turn 0, pinned memories and artifacts, the source harness's latest LLM compaction summary with the archive path, and the full active slice | Yes |
| Tier 3: Active-window overflow | Active post-compaction turns (or an uncompacted huge session) exceed `max_tokens` | Archives the full transcript to local Markdown, retains Turn 0, pinned memories, latest artifacts per kind, middle state switches, a compaction summary combining any prior LLM summary with the archive path, and newest turns up to 65% of budget | Yes |
| Single-turn payload bounding | Kept turns still exceed `max_tokens` due to a single giant tool output or message | Archives the full transcript verbatim and middle-truncates the oversized field inline using its estimated characters-per-token density | Yes |

- **Offline cross-machine `.rehitch` bundles (`export` and `import`), workspace remapping, and archive hardening:** Moving sessions across machines or operating systems uses deterministic ZIP archives verified against tampering, path traversal, and missing local paths before any target store is written.

| Bundle scenario | How Rehitch handles it | Security and workspace guards |
| --- | --- | --- |
| Hybrid export (default `rehitch export`) | Writes `manifest.json` (schema `1`, source OS, source workspace, credential-scrubbed `git` remote and branch hints, `includes_opaque_signatures` flag, per-entry SHA-256 digests), `canonical.json`, and raw `native/` files | Strips embedded URL credentials from `git remote` hints; switches to canonical mode automatically if `--exclude-current-turn` trims trailing records, if a subagent file has a name no bundle can carry, if an Antigravity or OpenCode session has child sessions, or if the source is an IDE-only Jetski transcript |
| Shareable export (`--canonical-only`, optional `--no-memories`) | Omits `native/` completely and writes only `manifest.json` and `canonical.json` | Guarantees zero cryptographic thinking signatures (`includes_opaque_signatures: false`) and zero workspace memory files inside the archive |
| Bare same-harness import (`A -> bundle -> A`, default `--mode auto` or `--mode native`) | Unpacks raw `native/` files via `INativeSessionPacker`, rewriting session IDs (unless `--preserve-id`), workspace paths, Claude project slugs, and Antigravity `file://` URIs while keeping native fidelity (`thinking.signature`, `encrypted_content`, `step_type = 23`, subagents, plans, todos, brain files) | Verifies raw ZIP central-directory `orig_filename` and normalized `filename` against Zip-Slip (file and directory entries, Windows backslashes and drive colons, null-byte smuggling), holds every recorded file name to the same rule, refuses a `--preserve-id` outside the harness's own form, refuses symlinks, enforces entry-count and streaming byte caps, verifies per-entry SHA-256 digests, and rolls back if read-back parity or remapped `cwd` fails |
| Cross-harness import (`A -> bundle -> B` or `--mode canonical`) | Routes `canonical.json` directly through `TransferService.transfer_loaded_session` | Strips all cryptographic signatures across vendor boundaries and applies standard reasoning omission, memory sync, and window-fitting rules; refuses `--preserve-id`, which needs the raw files |
| Missing workspace on Machine 2 | Raises `WorkspaceResolutionError` with source path, source OS, and sanitized git hints when `source_cwd` is absent or a Windows network path and `--cwd` is omitted, or when an explicit `--cwd` path does not exist and `--create-cwd` is omitted | Writes zero target files; prompts interactively in a terminal when `--cwd` is omitted; `--create-cwd --dry-run` validates without creating the missing folder |

### 4. Wire Grammar and Terminology

| Term or marker | Role and definition |
| --- | --- |
| Canonical Timeline | Ordered sequence of ten immutable domain event kinds: `user_message`, `assistant_message`, `tool_exchange`, `reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `compaction`, and `interrupted_turn` |
| `<rehitch-origin v="1" meta="...">` | Turn-0 provenance header storing the flat base64url JSON `OriginStamp` hop chain plus concise target-model guidance [ietf2006] [ietf2017] |
| `<rehitch-event v="1" kind="..." meta="...">` | Inline envelope carrying one non-native event at its exact `turn_index`, pairing escaped readable text with canonical base64url JSON metadata |
| `rehitch__<source>__<tool>` | Deterministic foreign tool identifier that unwraps back to its native name when returning to `<source>` without pairwise translation tables |
| `[rehitch-tool-meta: <base64url>]` | Optional first-line tool output header emitted only when a foreign tool name exceeded 64 characters or required character sanitization |
| `[rehitch-attachment ...]` | Confined Antigravity step marker linking a text step to a decoded binary file under `brain/<session_id>/attachments/`, guarded against symlinks and path traversal |
| `<!-- rehitch:begin ... -->` / `<!-- rehitch:end -->` | Managed Markdown fence isolating synced memories inside `MEMORY.md` so repeated syncs replace in place without altering user-authored notes |
| `<!-- managed-by: rehitch-skill-v1 -->` | Ownership sentinel written inside `/rehitch` `SKILL.md` files by `rehitch init` so unmanaged user skills are never overwritten or removed |
| `.rehitch` Portable Bundle | Deterministic SHA-256 verified ZIP archive carrying `manifest.json`, `canonical.json`, and optional `native/` files for offline cross-machine moves |
| Bare Native Restore (`--mode native`) | Same-harness cross-machine import (`A -> bundle -> A`) that restores raw native files while remapping session IDs, workspace paths, project slugs, and URIs under read-back verification |
| Workspace Remapping (`--cwd` / `--create-cwd`) | Explicit binding of an imported session to Machine 2's repository path, refusing absent or network source workspaces and absent explicit `--cwd` paths unless created or bound cleanly |
| Settled Turn Boundary | Last complete user-and-assistant exchange with zero dangling user prompts or unclosed `tool_use` calls |
| Active Window | Estimated model-visible tokens from the latest `CompactionEvent` onward, distinct from cumulative historical tokens across earlier compacted epochs |
| Overflow Archive | Local UTF-8 Markdown file at `<REHITCH_DATA_HOME>/archives/<id>-overflow.md` written whenever Tier 2, Tier 3, or oversized-turn fitting runs |
| `FileTransactionJournal` | Atomic multi-file and SQLite row-level write journal rolled back byte for byte whenever write or read-back parity fails |
| Read-Back Parity | Mandatory post-write check that re-reads the emitted target store through the target adapter and verifies turn, tool, compaction, workspace, and provenance counts before committing |
| Release-Family Guard | CLI compatibility check accepting patch updates within tested `major.minor.x` series (`agy` `1.1.x`, `1.4.x`, `1.5.x`, `1.6.x`; `opencode` `2.0.x`) and blocking untested minor or major jumps unless `--allow-untested-cli` is passed |
| Metadata Catalog | Incremental SQLite index (`catalog.db`) keyed by `(mtime_ns, byte_size)` storing session titles, IDs, counts, and paths with zero conversation bodies |

### 5. Empirical Findings, Live-Testing Lessons, and Known Limitations

Recent empirical studies on coding-agent handoffs motivate both full-context preservation and clear boundary controls. `Handoff Debt` [kc2026] finds that context-bearing handoffs reduce median successor agent events by 20% to 59% and cumulative prompt tokens by 42% to 63% compared with repository-only takeovers. `The Handoff Tax` [ganz2026] evaluates 58,000 SWE-bench runs and identifies directional asymmetry. Preserving full trajectories benefits strong-to-weak model downshifts, while weak-to-strong rescue escalations can benefit from compacting noisy low-capability traces. Multi-turn model-switch benchmarks [khraishi2026] likewise measure directional drift across single-turn switches, motivating explicit `state_switch` tracking and strict provider-artifact filtering.

At the inquiry layer, four Supported claims in [the claim ledger](docs/claims/) hold deterministic offline verification across turn-graph reconstruction, multi-hop XML provenance, three-OS path and URI codecs, and boundary and overflow handling. Inside [the rehitch package arrow](arrows/rehitch/README.md), live Windows validation against installed Claude Code (`2.1.x`) and Antigravity (`1.5.x` and `1.6.2`) binaries established five runtime safeguards:

- **Default Claude reasoning omission:** Omits foreign prose reasoning summaries by default on Claude targets so resumed sessions avoid Anthropic `[reasoning_extraction]` refusals.
- **Concurrent Antigravity WAL upserts and attachments:** Updates `conversation_summaries.db` inside WAL-safe transactions while `agy.exe` is open, populates `raw_summary` protobuf blobs, and stores decoded binaries in confined brain attachments.
- **Native Antigravity compaction mapping:** Reads and writes native `step_type = 23` `CHECKPOINT` steps and filters `/compact` trigger records.
- **Minor release-family CLI guards:** Matches CLI versions by tested minor family across auto-updates while passing `AGY_CLI_DISABLE_AUTO_UPDATE=true` during probes.
- **Hardened cross-machine `.rehitch` bundles:** Rejects 1-byte SHA-256 archive tampering, raw ZIP path smuggling, unsafe preserved IDs, network workspaces, and nonexistent `--cwd` targets before writing any local store file.

Known limitations and open areas for future work remain explicit:

- **Offline-only verification on Codex and OpenCode so far:** Claude Code and Antigravity adapters are validated against live installed binaries, whereas Codex and OpenCode adapters currently rest on offline synthetic fixtures and documented schemas until tested against live binaries.
- **Codex UI sidebar index (`state_5.sqlite`):** Emitted Codex sessions write standard rollout JSONL files resumable via `codex resume <id>`, and do not yet insert rows into Codex's `state_5.sqlite` or `session_index.jsonl` picker tables.
- **Antigravity synthesized-checkpoint prompt slicing:** Native `step_type = 23` checkpoints read and write cleanly, while oversized multi-compacted transfers into Antigravity conservatively use Tier 2 archival until live `agy` prompt-token slicing on synthesized checkpoints is measured.
- **Encrypted Antigravity Desktop IDE `.pb` files:** Encrypted Desktop IDE trajectory files cannot be decoded offline from disk; Antigravity support covers Antigravity CLI SQLite databases and sibling Jetski `transcript.jsonl` transcripts.
- **Offline token estimation variance:** Whole-session estimates for English prose, source code, and JSON sit within `-3.3%` to `+6.2%` of `o200k_base` and `cl100k_base` offline, whereas non-Latin scripts vary more widely across vendor vocabularies and non-raster binary attachments use a 512-token fallback.
- **Offline local-only scope and open extensions:** Hosted cloud sync stays outside scope; offline cross-machine moves use self-contained `.rehitch` archives (`rehitch export` and `rehitch import`) with explicit workspace remapping. Community-friendly extensions such as optional compact escalation modes informed by [ganz2026], direct SSH transport over `.rehitch` archives, turn-level branching, incremental delta handoffs, Model Context Protocol server exposure, ATIF export, and automated secret redaction remain open directions.

## Core Architectural Pillars

Rehitch keeps Quiver's claim chain and strict jurisdiction split between the inquiry layer and the hosted arrow; [the map](docs/ARCHITECTURE.md) has the detail.

1. **The claim chain.** Four numbered questions in [the questions register](docs/QUESTIONS.md) decompose into immutable conjectures and Supported claims in [the claim ledger](docs/claims/), each quoting full measured outputs pinned to the host commit of `arrows/rehitch/` that produced them.
2. **Arrows under their own law.** The converter package lives whole under [arrows/rehitch/](arrows/rehitch/README.md) as a complete Keel arrow governed by its own `import-linter` contracts, strict `mypy`, offline `pytest`, and package documentation gate, linked only through [its arrow manifest](docs/arrows/rehitch.md).
3. **One provenance grammar, zero pairwise tables.** All sixteen ordered routes pass through one canonical domain timeline, base64url-backed `<rehitch-origin>` and `<rehitch-event>` envelopes, and prefixed foreign tool names rather than pairwise mappers.
4. **Offline deterministic verification.** Every local route, two-hop chain, 3-OS codec property, portable `.rehitch` archive check, overflow archive, and failed-write rollback runs offline under `pytest-socket` with zero network access and zero module monkeypatching.

## Project Structure

```text
rehitch/
├── arrows/                     # Complete instances of the artifact styles, each whole and under its own law
│   └── rehitch/                # A Keel-style Python package and CLI arrow
│
├── docs/                       # The inquiry's documents (the map lives at docs/ARCHITECTURE.md)
│   ├── QUESTIONS.md            # The aim, the four numbered questions, and their claims
│   ├── BIBLIOGRAPHY.md         # Every consulted specification and work, cited by key
│   ├── claims/                 # Immutable claim records holding the inquiry's verified knowledge
│   ├── arrows/                 # One living manifest per arrow
│   ├── decisions/              # This inquiry's own immutable decision records
│   └── inherited/              # Quiver's decision records, carried whole at the alignment pin
│
├── edition/                    # Overlay files laid over cut hand-made editions
├── scripts/                    # Tracked repository tooling (the inquiry audit, the edition tool)
├── AGENTS.md                   # Agent entry point and the documentation index
├── LICENSE                     # MIT license for the repository
└── STATE.md                    # Living project state
```

## Key Features

- **Traceable empirical claims:** Every Supported claim quotes measured outputs and pins the exact host commit of `arrows/rehitch/`, verified mechanically against git history in [0009. Turn-graph reconstruction verified across four harnesses](docs/claims/0009-turn-graph-reconstruction-verified-across-four-harnesses.md), [0010. XML provenance round-trips verified across multi-hop chains](docs/claims/0010-xml-provenance-round-trips-verified-across-multi-hop-chains.md), [0011. Project-slug and URI codecs verified across three operating systems](docs/claims/0011-project-slug-and-uri-codecs-verified-across-three-oses.md), and [0012. Boundary trimming and offline overflow archival verified](docs/claims/0012-boundary-trim-and-overflow-archival-verified-offline.md).
- **Bidirectional four-harness local coverage:** Local session conversion across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode, including concurrent Antigravity `1.5.x` and `1.6.x` WAL summary upserts, native `step_type = 23` `CHECKPOINT` steps, confined brain PNG round-trips, and OpenCode `2.0.x` `SessionTransfer.Data` bundles.
- **Offline cross-machine `.rehitch` archives:** Deterministic SHA-256 verified hybrid ZIP bundles (`rehitch export`, `rehitch inspect`, and `rehitch import`) supporting bare same-harness moves with workspace path, project slug, and `file://` URI remapping, cross-harness signature-stripped imports, credential-scrubbed git hints, missing-workspace and missing-`--cwd` refusal, and Zip-Slip/Zip-Bomb guards.
- **Provider-safe provenance and rollback:** Cryptographic signature stripping on every cross-vendor route, default Claude foreign-reasoning omission, transactional multi-file and SQLite row-level rollback on read-back mismatch, and offline three-tier compaction fitting.
- **Cross-platform Python package and CLI:** Interactive session picker (`rehitch`), scriptable `--json` subcommands, opt-in fenced `--sync-memories`, incremental SQLite metadata catalog, and sentinel-guarded `/rehitch` skill installer.
- **Two-tier mechanical governance:** Independent inquiry and package gates enforce document structure, template alignment, UTF-8 encoding, docstrings, hexagonal import layers, and strict typing across Linux, macOS, and Windows Continuous Integration.

## Getting Started

### 1. Install and Use the Package Arrow

```bash
# Enter the package arrow and create a Python 3.14+ virtual environment.
cd arrows/rehitch
python -m venv .venv
source .venv/bin/activate  # On Windows use: .venv\Scripts\activate
pip install -e .
pip install --group dev

# Inspect detected harnesses, list sessions, and run a verified transfer.
rehitch providers --json
rehitch list --limit 25
rehitch transfer <session-id-or-path> --to antigravity --exclude-current-turn --sync-memories

# Export, inspect, and import a portable .rehitch archive across machines.
rehitch export <session-id-or-path> -o session.rehitch
rehitch inspect session.rehitch
rehitch import session.rehitch --cwd /path/to/repo-on-machine-2 --sync-memories
rehitch import session.rehitch --to antigravity --cwd /path/to/repo-on-machine-2

# Run the package test, lint, import-contract, and type-check suite.
pytest && ruff check . && lint-imports && mypy src tests
```

### 2. Verification and Testing Components

Rehitch separates inquiry governance checks, deterministic offline package suites, and real-binary live host validation across five complementary components (full workshop audit commands are listed in [the inquiry guide](AGENTS.md) and [the package guide](arrows/rehitch/AGENTS.md)).

| Component | What it verifies | Where to run it |
| --- | --- | --- |
| Offline unit, fixture, and multi-hop suites | All sixteen single-hop routes, 64 two-hop chains, four-harness ring, portable `.rehitch` export/import across all four harnesses, Zip-Slip/symlink/Zip-Bomb/SHA-256 tamper rejection, credential-scrubbed git hints, missing-workspace and missing-`--cwd` refusal, signature stripping, concurrent WAL upserts, `step_type = 23` checkpoints, brain attachments, memory fences, rollback drills, and zero Unix-only standard-library imports under `pytest-socket` with zero module patching | `pytest` inside `arrows/rehitch/` |
| Derandomized Hypothesis property suites | Provenance XML round-trips without nesting, tool-prefix stability, settled turn boundaries, Linux, macOS, and Windows `file://` URI round-trips, provenance-invariant token sizing, unsafe ZIP archive path rejection (including raw central-directory backslashes and null-byte smuggling), and lossless transfer and bundle facade translation | Included in `pytest` inside `arrows/rehitch/` |
| Static, hexagonal-layer, and type gates | Ruff lint and credential heuristics (`S105`, `S106`), `import-linter` Dependency Rule contracts, strict `mypy`, wheel/sdist build check, and cross-OS matrix runs on Linux, macOS, and Windows | `ruff check . && lint-imports && mypy src tests` inside `arrows/rehitch/` |
| Inquiry and package documentation audits | Living-document budgets, question-to-claim links, bibliography standings, stale pins, record immutability, template alignment, and planted-defect self-proofs, plus public edition cutting selftests | Commands listed in [the inquiry guide](AGENTS.md) and [the package guide](arrows/rehitch/AGENTS.md) |
| Live host validation prompt suite | Four harness-agnostic, OS-adaptive prompts for real installed CLIs on Windows, macOS, and Linux covering end-to-end transfers, read-only schema-drift and compaction probes, controlled A/B refusal ablations, and two-stage scoped sandbox cleanup | [the live validation prompt suite](arrows/rehitch/docs/LIVE-VALIDATION.md) |

## Conventions

The project's conventions live in the rulebook, [docs/CONVENTIONS.md](docs/CONVENTIONS.md) and the documents it names. It holds the documentation system (a vendor-neutral [AGENTS.md](AGENTS.md) as the agent entry point and the single index of every document, [STATE.md](STATE.md) as the living project state, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the current map, and immutable records under [docs/decisions/](docs/decisions/) and [docs/claims/](docs/claims/) as the reasoning and the knowledge behind every settled choice), the claim rules with their pins and figures, the pass rules and the prose law in the documents it names. Those files are normative and must not be modified; the rationale behind the system itself is recorded in the style's founding decision record, 0001.

The rulebook is owned at the style level. A project built from this template never changes it locally, and an improvement discovered while refactoring against the template is not kept as a private advantage; the project's `UPSTREAM.md` carries it back to the template as [AGENTS.md](AGENTS.md) describes, where it is verified and, if it holds, adopted for every project that follows the style.

## License

This work is under an [MIT](https://choosealicense.com/licenses/mit/) License.
