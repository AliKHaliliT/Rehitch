# rehitch

A deterministic local session converter that transfers AI coding-assistant histories across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode while preserving chronological provenance, replayable tool chains, subagents, artifacts, and memories.

Built from [Keel](https://github.com/AliKHaliliT/My-Styles/tree/main/Keel), the package template of the My-Styles family, and hosted as an arrow of the [Rehitch](../../) inquiry. It carries Keel's hexagonal architecture, strict import contracts, offline test suite, and documentation spine whole under this arrow's own jurisdiction. Local session stores across Linux, macOS, and Windows are in scope; cloud and remote session sync stay outside this package.

## The Philosophy: Why Does This Exist?

Developers move mid-task across local AI coding harnesses when hitting rate limits, changing models, or pairing one harness's planning tools with another's execution speed. Existing approaches leave a recurring trade-off. Prompt-injection tools flatten rich sessions into truncated Markdown briefings that discard native turn structure, tool outputs, and picker lineage. Native converters either drop non-native records such as subagents, memories, artifacts, and model switches, or rely on fragile pairwise tool-renaming tables that break when a vendor updates its storage schema.

`rehitch` builds on open-source clean-room research across the ecosystem, especially [xhluca/session-migrate](https://github.com/xhluca/session-migrate) for its disciplined multi-harness format work and [yigitkonur/cli-continues](https://github.com/yigitkonur/cli-continues) for pioneering practical multi-agent continuation workflows (see [NOTICE](NOTICE)). Studying those tools alongside the wider open-source, commercial, vendor-native, and protocol landscape exposes concrete gaps that `rehitch` addresses directly.

### Field Landscape, Gaps, and Where rehitch Stands

| Ecosystem category | Representative tools | What they solve well | Gaps left open for cross-harness local continuity | How `rehitch` solves them |
| --- | --- | --- | --- | --- |
| Prompt-injection and briefing tools | `yigitkonur/cli-continues`, `wilbeibi/catchup`, `hacktivist123/agent-session-resume`, AgentDrive | Broad read-only harness coverage and quick Turn-0 Markdown handoffs | Never synthesize native resumable target stores; truncate history, flatten tool chains, and drop attachments and compaction checkpoints | Writes native resumable stores across all sixteen ordered routes with full replayable tool chains, attachments, and native compactions |
| Native store converters | `xhluca/session-migrate`, `Dicklesworthstone/cross_agent_session_resumer` (`casr`), `1va7/opal-bridge`, `aytzey/showagent` | Direct target-store synthesis (`session-migrate` across 18 harnesses; `opal-bridge` on Claude and Codex) | `session-migrate` is Linux-only, hard-pinned to `agy` 1.1.16 and 1.4.12, requires stopping `agy`, and drops Antigravity compaction, images, subagents, memories, and artifacts; `casr` and `showagent` treat Antigravity as read-only (`casr` also treats OpenCode 1.x and 2.x as read-only; `showagent` drops tool calls); `opal-bridge` covers only two harnesses via pairwise tool maps | Runs natively on Windows, macOS, and Linux; writes Antigravity 1.5.x concurrently under SQLite write-ahead log (WAL) locks with native `CHECKPOINT` steps and image round-trips; replaces pairwise maps with one self-unwrapping provenance grammar |
| Commercial and cloud-hybrid platforms | SpecStory, Entire, Oathe, MemoryRouter | Team search, Git commit checkpoints, task verification, and hosted cloud sync | SpecStory documents that it cannot synthesize Antigravity command-line interface (CLI) stores; Oathe does not copy conversations; memory vaults capture distilled facts without chronological transcripts | Runs offline on local stores with zero cloud dependency, zero network calls, and full chronological transcript fidelity |
| Vendor-native imports | Codex `/import`, Claude Code `/import`, Antigravity `agy plugin import`, OpenCode 2.0 export/import | Fast one-way onboarding or same-harness portability | Codex `/import` pulls up to 50 recent 30-day chats strictly one way into Codex; Claude `/import` and Antigravity migration tools import configs and skills only, with zero transcripts; OpenCode transfer bundles target OpenCode alone | Supports symmetric bidirectional transfers and multi-hop return chains (`A -> B -> C -> A`) across all four harnesses |
| Open standards and protocols | Agent Client Protocol (ACP), Agent Host Protocol (AHP), Agent Trajectory Interchange Format (ATIF v1.8), Model Context Protocol (MCP) | Live editor remote procedure calls, same-host multi-device continuity, evaluation logging, and shared tool servers | ACP does not prescribe disk persistence; AHP connects clients to one host rather than translating local stores; ATIF is one-way evaluation logging that no local CLI resumes natively | Synthesizes native disk stores each target CLI resumes directly today |

The `rehitch` stance rests on five concrete advantages over existing alternatives.

- **Cross-platform native Antigravity 1.5.x writing:** Supports Windows, macOS, and Linux, updates `conversation_summaries.db` concurrently while `agy.exe` holds its WAL file open, populates `raw_summary` protobuf metadata, emits native `step_type = 23` `CHECKPOINT` steps, and round-trips image attachments through confined brain storage.
- **Idempotent multi-hop provenance without pairwise tool tables:** Encodes non-native records in one base64url Extensible Markup Language (XML) grammar and prefixes foreign tools deterministically so multi-hop chains (`A -> B -> C -> A`) never nest wrappers, double-prefix tool names, or duplicate memories and artifacts.
- **Full ten-event-kind fidelity with live provider-safeguard hygiene:** Preserves user turns, assistant turns, tool exchanges, subagents, artifacts, memories, model switches, compactions, attachments, and interrupted-turn notices while stripping cryptographic signatures on every route and omitting foreign reasoning summaries by default when targeting Claude Code.
- **Settled turn-boundary trimming and offline three-tier window fitting:** Trims unfinished tool calls or active `/rehitch` turns cleanly, passes multi-compacted sessions straight through to replay-capable targets when their active window fits, and archives true overflows to local Markdown without calling a Large Language Model (LLM).
- **Transactional rollback with mandatory read-back parity:** Commits target files and SQLite rows through an atomic journal, reads the written target back through the target adapter, and reverts every created file, backup, and summary row if parity fails.

## The Domain: Cross-Harness Session Portability

Transferring an in-flight coding session across four independent harnesses exposes hard boundaries between what local persistence makes recoverable, what provider APIs restrict, and what cryptography makes impossible.

### Field Boundaries: Recoverable, Restricted, and Impossible

| Boundary class | Session data | Why it lands in this class | How `rehitch` treats it |
| --- | --- | --- | --- |
| Recoverable natively or via provenance | User and assistant messages, tool calls and outputs, error flags, turn-graph order, subagents, plans, checklists, workspace memories, native compaction summaries, model switches, inline raster images, git branch, and workspace path | Persisted in plaintext JavaScript Object Notation Lines (JSONL), SQLite tables, Markdown files, or unencrypted Protocol Buffers (protobuf) steps on local disk | Reconstructed into one canonical timeline and written natively or inside lossless `<rehitch-event>` envelopes |
| Provider-restricted or cold on transfer | Third-party prose reasoning summaries, provider prompt-cache prefixes, live background processes, and open terminal sessions | Anthropic's server-side `[reasoning_extraction]` safeguard refuses resumed Claude sessions that inline third-party reasoning summaries; prompt caches never transfer across vendors; ephemeral operating system (OS) processes do not exist on disk | Strips reasoning summaries by default when targeting Claude (overridable via `--include-reasoning`) while keeping them on other targets; records only persisted command output |
| Fundamentally impossible to transfer | Cryptographic reasoning signatures (Claude `thinking.signature`, Codex `encrypted_content`, Antigravity step field-14 blobs), Antigravity Desktop Integrated Development Environment (IDE) encrypted `.pb` files, unpersisted server-only thinking text, cloud-only sessions, and exact offline cross-vendor token counts | Signed or encrypted with vendor-private server keys, never written in readable form to local disk, or dependent on closed remote tokenizers | Cryptographic signatures are stripped on all sixteen routes and counted in transfer reports; encrypted IDE `.pb` files and cloud stores stay outside offline local conversion; token counts use a calibrated offline estimator |

### Harness Storage Layouts and Native Quirks

Each supported harness persists transcripts, compactions, memories, and binary attachments differently.

| Dimension | Claude Code (`claude`) | OpenAI Codex (`codex`) | Google Antigravity (`antigravity`) | OpenCode (`opencode`) |
| --- | --- | --- | --- | --- |
| Native store layout | Append-only JSONL under `~/.claude/projects/<project-slug>/<uuid>.jsonl` linked by `uuid` and `parentUuid` | Dual `legacy` and ordinal-checked `paginated` JSONL rollouts under `~/.codex/sessions/YYYY/MM/DD/` | Per-conversation WAL SQLite `.db` files with protobuf `steps` under `~/.gemini/antigravity-cli/conversations/`, indexed by `conversation_summaries.db`, plus sibling Jetski `transcript.jsonl` discovery | Local SQLite database (`opencode.db`) spanning legacy v1 and v2 (`session_v2`, `session_message`) tables; safe writes emit v2 `SessionTransfer.Data` JSON bundles imported through the `opencode` CLI |
| Turn graph and compaction | Parent-linked directed acyclic graph with abandoned retry branches and `compact_boundary` logical back-edges plus `isCompactSummary` user records; native `/compact` emits local-command wrapper records | Sequential rollout events (`event_msg`, `response_item`, `turn_context`, `update_plan`) plus native `compacted` checkpoint entries | Integer `step_type` protobuf rows (`14` user input, `15` planner, `132` tool result, `23` `CHECKPOINT` compaction with `<summary>` text and manual/auto flag); `/compact` writes a trigger step before `step_type = 23` | Structured message and part records with native compaction parts; `opencode.db` is read strictly read-only (`?mode=ro`) with per-session byte and record bounds |
| Subagents and artifacts | Sidecar `subagents/agent-*.jsonl` files, `todos/*.json` checklists, and `~/.claude/plans/*.md` plan files | Sibling subagent rollout streams linked by parent ID and `update_plan` checklists | Session-scoped Markdown under `~/.gemini/antigravity/brain/<id>/` (`implementation_plan.md`, `task.md`, `walkthrough.md`, falling back to latest `.resolved*` snapshots) | Child rows linked via `parentID` inside `opencode.db` and `SessionTransfer.Data` bundles |
| Native memory model | Per-project directory `~/.claude/projects/<slug>/memory/` holding auto-loaded `MEMORY.md` (bounded to 200 lines / 24 KB) plus topic `.md` files with YAML frontmatter (top-level or nested `metadata.type`) | Single global `~/.codex/memories/MEMORY.md` shared across all projects | Global read-only `~/.gemini/antigravity/knowledge/*` items referenced by workspace Uniform Resource Identifier (URI), plus session-scoped `brain/<id>/imported_memories.md` | No dedicated native project memory file; memories travel inline inside transferred sessions |
| Image attachments | Inline base64 image blocks inside user messages and `tool_result` blocks | Inline image content blocks inside rollout messages | Protobuf steps store text only; `rehitch` materializes binary attachments under `brain/<id>/attachments/` with confined `[rehitch-attachment ...]` markers | Inline media parts inside `SessionTransfer.Data` JSON bundles |
| Reasoning and safeguards | Signed `thinking` blocks (newer models often emit zero visible thinking text plus long signatures); Anthropic API refuses foreign prose reasoning summaries via `[reasoning_extraction]` | Encrypted reasoning blobs (`encrypted_content`) alongside optional readable summaries | Planner response `field 14` opaque binary signatures alongside optional prose reasoning summaries | Provider-specific reasoning parts and signature metadata |
| Version guard and concurrency | None required for JSONL writes; cross-OS forward project slugging (`D--...` on Windows, `-...` on Linux and macOS) | None required for JSONL rollouts | Release-family guard accepts `agy` `1.1.x`, `1.4.x`, and `1.5.x` (rejects untested minor or major jumps unless `--allow-untested-cli`); updates `conversation_summaries.db` in place via `BEGIN IMMEDIATE` WAL transactions so Windows transfers succeed while `agy.exe` stays open | Release-family guard accepts `opencode` `2.0.x` (rejects untested families unless `--allow-untested-cli`); supports offline `--output-bundle` when the CLI is absent |

### Scenario Behavior

`rehitch` resolves six recurring operational scenarios deterministically without network access.

- **Single-hop, return-hop, and multi-hop chains (`A -> B`, `A -> B -> A`, `A -> B -> C -> D -> A`):** Every read unwraps existing `<rehitch-origin>` and `<rehitch-event>` tags and decodes `rehitch__<source>__<tool>` identifiers back to canonical events before re-emitting for the new target. Returning to `A` after zero edits or after real edits in `B` yields one flat `<rehitch-origin v="1">` hop chain with zero nested wrappers, restores native `A` tool names for work authored in `A`, keeps single-level `rehitch__B__*` prefixes for edits authored in `B`, preserves pre-switch and post-switch model attribution plus `gitBranch`, and prevents duplicate memories or artifacts. Branched Claude `uuid` trees drop abandoned dead sibling branches, and crash-truncated trailing JSONL lines plus UTF-8 byte-order marks and Windows carriage-return line endings normalize safely on read.
- **Tool calls, errors, and giant outputs:** Tool invocations replay natively without pairwise translation tables. When a tool originated in another harness, `rehitch` emits `rehitch__<source>__<tool>` bounded to 64 API-safe characters; if sanitization or truncation occurs, it appends a 6-character SHA-256 digest and prefixes the output with `[rehitch-tool-meta: <base64url>]` so later reads recover the exact original tool name and harness. Error states (`is_error`) travel intact. If a single tool output or message alone exceeds the target context budget, `rehitch` archives the full verbatim payload to local Markdown and replaces the inline body with a bounded middle-truncated excerpt citing the archive path.
- **Memory files without and with `--sync-memories`:** Without `--sync-memories`, `rehitch` never modifies Claude's or Codex's native `MEMORY.md` files; workspace memories still travel inside the transferred conversation as `<rehitch-event kind="memory_snapshot">` blocks (and Antigravity materializes session-scoped `brain/<id>/imported_memories.md` without touching global `knowledge/`). With `--sync-memories`, `rehitch` writes plain readable Markdown inside managed `<!-- rehitch:begin ... -->` and `<!-- rehitch:end -->` fences, keeping all existing user notes intact, enforcing Unix line-feed endings, staying inside Claude's 195-line and 24 KB safe ceiling, scoping Codex entries by workspace `cwd` so unrelated repositories stay untouched, and deduplicating identical `MEMORY.md` bodies across multi-hop transfers so hop 1 notes never self-echo.
- **Interrupted turns and `/compact` wrappers:** Passing `--exclude-current-turn` trims an in-flight `/rehitch` prompt at the tail. On every transfer, trailing unfinished `tool_use` calls lacking a `tool_result` or unanswered trailing user prompts trim back to the last settled conversational turn with an explicit `InterruptedTurnEvent` warning advising the target assistant to inspect repository state. Pure native compaction trigger records (Claude `<command-name>/compact</command-name>` and `<local-command-stdout>` wrappers, and Antigravity `step_type = 14` `/compact` steps) filter cleanly without triggering false dangling-turn warnings.
- **CLI version guards, concurrency, and transactional rollback:** Release-family guards accept patch updates within tested minor series (`agy` `1.1.x`, `1.4.x`, `1.5.x`; `opencode` `2.0.x`) and fail closed with zero writes on untested minor or major jumps unless `--allow-untested-cli` is supplied. Antigravity updates `conversation_summaries.db` inside WAL-safe `BEGIN IMMEDIATE` SQLite transactions so Windows transfers run while `agy.exe` holds `-wal` open, and `FileTransactionJournal` rolls back every created file, backup, and SQLite row whenever write or read-back parity fails.
- **Context windows, three-tier compaction fitting, and offline token estimation:** Default target budgets are `160,000` tokens for Claude Code, Antigravity, and OpenCode, and `220,000` tokens for Codex, leaving 20% headroom below standard 200k and 272k windows. Explicit `[1m]` model suffixes on Claude and OpenCode and `gemini-` models on OpenCode uplift automatically to `800,000` tokens; Antigravity remains at `160,000` by default because users can resume with either 200k or 1M models inside the same workspace, and any caller can override with `--max-tokens`. Token counts come from a zero-dependency content-only offline estimator that scores model-visible text using Byte-Pair Encoding patterns (excluding internal provenance fields) and sizes Portable Network Graphics (PNG), JPEG, GIF, and WebP images from raster header pixel dimensions clamped to `[256, 1600]` tokens instead of inflated base64 byte lengths.

| Session and budget scenario | Condition | How `rehitch` handles it | Archive file written? |
| --- | --- | --- | --- |
| Normal session within budget | Total estimated tokens fit `max_tokens` | Transfers the complete canonical timeline verbatim with native compactions intact | No |
| Tier 1: Multi-compacted session (even > 1M total) into replay-capable target (`claude` or `opencode`) | Active tokens from the latest `CompactionEvent` onward fit `max_tokens` | Passes the entire multi-compaction timeline straight through natively so the target harness keeps its own compaction history | No |
| Tier 2: Multi-compacted session into non-replay target (`codex` or `antigravity`) | Total tokens exceed `max_tokens`, but Turn 0 + pinned memories and artifacts + latest native compaction summary + active post-compaction slice fit `max_tokens` | Archives pre-boundary history to local Markdown and preserves Turn 0, pinned memories and artifacts, the source harness's latest LLM compaction summary with the archive link, and the full active slice | Yes |
| Tier 3: Huge uncompacted session or oversized active slice | Active turns alone exceed `max_tokens` (for example 600k uncompacted into 160k) | Archives the complete unfitted transcript to local Markdown, retains Turn 0, pinned memories, latest artifacts per kind, middle state switches, a compaction summary combining any prior LLM summary with the archive path, and newest turns up to 65% of budget | Yes |
| Oversized single-turn tool dump or message | Kept turns alone still exceed `max_tokens` | Archives the full transcript verbatim and middle-truncates the oversized payload inline proportionally to its estimated characters-per-token density | Yes |

### Terminology and Wire Grammar

| Term or marker | Meaning and role in `rehitch` |
| --- | --- |
| Canonical Timeline | Ordered sequence of immutable domain events across ten kinds: `user_message`, `assistant_message`, `tool_exchange`, `reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `compaction`, and `interrupted_turn` |
| `<rehitch-origin v="1" meta="...">` | Single header prepended once on Turn 0 storing the flat base64url JSON `OriginStamp` chain (harnesses, session IDs, models, workspaces, timestamps) plus concise model guidance |
| `<rehitch-event v="1" kind="..." meta="...">` | Inline wrapper carrying one non-native event at its exact `turn_index`, pairing escaped human-readable prose with canonical base64url JSON metadata for lossless unwrapping |
| `rehitch__<source>__<tool>` | Deterministic cross-harness tool name preserving the tool's original harness without pairwise translation tables; unwraps cleanly when returning to `<source>` |
| `[rehitch-tool-meta: <base64url>]` | Optional first-line output header emitted only when a foreign tool name exceeded 64 characters or needed sanitization, preserving the exact original identifier |
| `[rehitch-attachment ...]` | Step marker linking an Antigravity text step to a decoded binary file stored strictly under `brain/<session_id>/attachments/`, verified against symlinks and path traversal |
| `<!-- rehitch:begin ... -->` / `<!-- rehitch:end -->` | Managed Markdown memory fence isolating synced cross-harness notes inside `MEMORY.md` so re-syncs replace in place without touching user-authored notes |
| `<!-- managed-by: rehitch-skill-v1 -->` | Ownership sentinel written inside `/rehitch` `SKILL.md` files by `rehitch init`, guaranteeing installs and uninstalls never overwrite or delete unmanaged user skills |
| Settled Turn Boundary | Last complete user-and-assistant exchange with zero dangling prompts or unclosed `tool_use` calls |
| Active Window | Estimated model-visible tokens from the latest `CompactionEvent` onward, distinct from total cumulative file tokens across prior compacted epochs |
| Overflow Archive | Local UTF-8 Markdown file under `<REHITCH_DATA_HOME>/archives/<id>-overflow.md` storing the full un-truncated transcript whenever Tier 2, Tier 3, or oversized-turn fitting fires |
| `FileTransactionJournal` | Atomic write journal recording exclusive creates, backup-protected replacements, and SQLite row-level cleanup callbacks so any write or read-back failure reverts cleanly |
| Read-Back Parity | Mandatory post-write pass that reads the written target back through the target adapter and verifies turn, tool, compaction, and provenance counts before committing |
| Release-Family Guard | Compatibility check accepting patch releases within tested `major.minor.x` CLI families (`agy` `1.1.x`, `1.4.x`, `1.5.x`; `opencode` `2.0.x`) while refusing untested minor or major jumps unless `--allow-untested-cli` is passed |
| Metadata Catalog | Incremental SQLite index at `<REHITCH_DATA_HOME>/catalog.db` keyed by `(mtime_ns, byte_size)` storing titles, IDs, counts, and paths with zero conversation bodies |

### Research Findings, Live-Testing Realizations, and Open Limitations

Empirical literature on mid-trajectory coding-agent handoffs reinforces `rehitch`'s core thesis while clarifying its boundaries. KC and Budathoki (*Handoff Debt*, `arXiv:2606.02875`) report that context-bearing handoffs cut successor agent events by 20% to 59% and prompt tokens by 42% to 63% relative to repository-only takeovers. Ganz et al. (*The Handoff Tax*, AWS Agentic AI, `arXiv:2608.24358`) measure directional asymmetry across 58,000 SWE-bench runs. Preserving full trajectories strongly improves strong-to-weak model downshifts, whereas weak-to-strong escalations can perform better when noisy low-capability traces are compacted.

Live cross-harness validation on Windows against real Claude Code and Antigravity binaries establishes four production safeguards inside this package:

- **Default Claude reasoning omission:** Strips third-party reasoning summaries by default on Claude targets so resumed sessions do not trip Anthropic's `[reasoning_extraction]` safeguard (see [0012. Omit reasoning summaries by default when targeting Claude](docs/decisions/0012-omit-reasoning-summaries-by-default-when-targeting-claude.md)).
- **Concurrent Antigravity WAL upserts and brain attachments:** Replaces whole-file summary swaps with in-place SQLite WAL transactions, populated `raw_summary` protobuf metadata, and confined brain binary attachments (see [0011. Support agy 1.5.31 schema, WAL-safe summary upsert, and brain attachments](docs/decisions/0011-support-agy-1-5-31-wal-upsert-and-brain-attachments.md)).
- **Native Antigravity compaction mapping:** Reads and writes `step_type = 23` `CHECKPOINT` protobuf rows and filters `/compact` trigger steps (see [0013. Map native Antigravity CHECKPOINT protobuf steps](docs/decisions/0013-map-native-antigravity-checkpoint-steps.md)).
- **Minor release-family CLI guards:** Accepts patch updates within tested minor series (`agy` `1.1.x`, `1.4.x`, `1.5.x`; `opencode` `2.0.x`) so routine CLI auto-updates do not break transfers while untested minor or major jumps still fail safely (see [0014. Match Antigravity CLI compatibility by tested minor release families](docs/decisions/0014-match-antigravity-cli-by-minor-release-family.md)).

Several real limitations remain explicit so operators know exact boundaries before transferring:

- **Offline-only verification for Codex and OpenCode:** Claude Code and Antigravity adapters are live-validated against real installed binaries, whereas Codex and OpenCode adapters rest on offline synthetic fixtures and documented schemas until live CLI testing runs on a machine with those binaries installed.
- **Codex sidebar registration (`state_5.sqlite`):** `rehitch` writes standard Codex rollout JSONL files resumable via `codex resume <id>`, and does not yet register rows into Codex's `state_5.sqlite` or `session_index.jsonl` sidebar indexes used by newer Codex desktop and CLI pickers.
- **Antigravity synthetic-checkpoint prompt slicing:** Native `step_type = 23` `CHECKPOINT` steps read and write cleanly, while oversized multi-compacted sessions targeting Antigravity remain on Tier 2 archival until live `agy` prompt-token slicing at synthesized checkpoints is measured.
- **Antigravity Desktop IDE `.pb` files:** Encrypted Desktop IDE trajectory files cannot be read offline from disk; Antigravity support covers Antigravity CLI SQLite databases and sibling Jetski `transcript.jsonl` stores.
- **Offline token estimation variance:** Whole-session estimates for English prose, code, and JSON sit within `-3.3%` to `+6.2%` of OpenAI `o200k_base` and `cl100k_base` tokenizers (see [0010. Estimate context tokens with a content-only offline heuristic](docs/decisions/0010-estimate-tokens-with-content-only-offline-heuristic.md)), whereas non-Latin scripts vary more widely across vendor vocabularies and non-raster binary attachments use a fixed 512-token fallback.
- **Local-only scope and open roadmap items:** Cloud or cross-machine sync is permanently out of scope. Optional capabilities such as direction-aware compact handoff modes (`--mode compact`), turn-level branching, incremental delta ping-pong, MCP server exposure, and automated secret redaction remain open future extensions.

## Core Architectural Pillars

`rehitch` keeps Keel's Dependency Rule, inner layers never depending on outer ones, and four load-bearing decisions shape the package; [the map](docs/ARCHITECTURE.md) has the detail.

1. **One canonical XML provenance grammar.** Non-native events travel inline under `<rehitch-origin>` and `<rehitch-event>` envelopes while foreign tools adopt deterministic `rehitch__<source_harness>__<tool>` identifiers, preventing wrapper nesting and prefix stacking across multi-hop chains (see [0002. Preserve non-portable events inline under one XML grammar](docs/decisions/0002-preserve-non-portable-events-inline-under-one-xml-grammar.md)).
2. **Settled turn-boundary normalization.** Unfinished trailing tool calls, dangling user prompts, and active `/rehitch` turns trim back to the last settled conversational pair with an explicit `InterruptedTurnEvent` notice (see [0003. Cut transfers at the last settled turn boundary](docs/decisions/0003-cut-transfers-at-the-last-settled-turn-boundary.md)).
3. **Three-tier active-window compaction fitting.** Multi-compacted sessions whose active slice fits a compaction-aware target pass through natively with zero archive dump, non-replay targets keep the source harness's latest LLM compaction summary, and true active-window overflows archive verbatim to local Markdown offline (see [0008. Fit active compaction windows and bound OpenCode reads per session](docs/decisions/0008-fit-active-compaction-windows-and-bound-opencode-per-session.md) and [0009. Default Antigravity context budget to 160k tokens](docs/decisions/0009-default-antigravity-budget-to-160k-safe-window.md)).
4. **Transactional writes with read-back parity and safe CLI boundaries.** Every transfer writes through `FileTransactionJournal`, reads OpenCode databases strictly read-only while importing via the public CLI, updates Antigravity summaries via WAL-safe transactions, and rolls back every created file, backup, and row on verification mismatch (see [0005. Import OpenCode bundles via public CLI and never write private SQLite tables](docs/decisions/0005-import-opencode-via-public-cli-not-direct-sqlite.md)).

## Project Structure

```text
rehitch/
├── src/
│   └── rehitch/                # The installable package
│       ├── core/               # Frozen RehitchConfig, namespaced logging, fault-isolated plugin discovery
│       ├── domain/             # Exceptions, port Protocols, immutable Pydantic domain schemas
│       ├── services/           # Provenance XML codec, turn-boundary trimmer, window fitter, catalog, transfer
│       ├── adapters/           # 3-OS atomic filesystem, four harness adapters, registry, SQLite catalog, skills
│       └── facade/             # Guarded RehitchEngineBuilder, RehitchEngine SDK, outbound translators, CLI
│
├── docs/                       # Technical documentation (the annotated map lives at docs/ARCHITECTURE.md)
├── edition/                    # Overlay workflow for cut public editions
├── scripts/                    # The docs audit and the edition tool
├── tests/                      # Offline test suite mirroring src/, plus linguist-generated synthetic fixtures
├── AGENTS.md                   # Agent entry point and the documentation index
├── NOTICE                      # Clean-room format reference attributions
├── STATE.md                    # Living project state
└── pyproject.toml              # PEP 621 metadata, hatchling build backend, ruff, mypy, import-linter, pytest
```

## Key Features

- **Sixteen local conversion routes:** Bidirectional local transfer across `claude`, `codex`, `antigravity`, and `opencode` with cryptographic reasoning signatures stripped on every route and foreign reasoning summaries omitted by default on Claude targets.
- **Idempotent multi-hop chains:** Full unwrap and re-emit across every two-hop chain and four-harness ring with zero wrapper nesting, zero double-prefixed tools, and zero duplicate memories or artifacts.
- **Native Antigravity 1.5.x and OpenCode 2.0 fidelity:** Concurrent SQLite WAL summary upserts with `raw_summary` protobuf metadata, native `step_type = 23` `CHECKPOINT` compactions, confined brain PNG round-trips, and read-only OpenCode SQLite parsing paired with validated v2 `SessionTransfer.Data` bundles.
- **Cross-platform path and URI codecs:** Deterministic Linux, macOS, and Windows store resolution, forward Claude project slugging, and RFC `file://` URI round-tripping with zero Unix-only standard-library imports.
- **Offline active-window fitting and content-only token sizing:** Three-tier compaction handling, local Markdown overflow archival, giant single-turn output bounding, and vision raster-header token estimation with zero external dependencies or network traffic.
- **Incremental SQLite session catalog:** Indexes session metadata by `(mtime_ns, byte_size)` without storing conversation bodies, supporting unordered multi-token search across titles, IDs, and workspace paths.
- **Managed `/rehitch` skill installer:** Installs and removes sentinel-guarded `SKILL.md` commands across all four harness configuration directories via `rehitch init` without altering unmanaged user files.
- **Guarded SDK and interactive CLI:** Synchronous `RehitchEngineBuilder` and `RehitchEngine` library surface paired with an interactive terminal session picker (`rehitch`) and scriptable `--json` subcommands.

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

# Run the package gate
pytest
ruff check . && lint-imports
mypy src tests
python scripts/audit_docs.py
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
report = engine.transfer("11111111-1111-4111-8111-111111111111", "codex", dry_run=True)
print(report.target_harness, report.resume_command)
```

### 4. Shipping a Third-Party Harness Adapter

Expose an `IHarnessAdapter` implementation (class or zero-argument factory) under the `rehitch.harnesses` entry-point group:

```toml
[project.entry-points."rehitch.harnesses"]
my_harness = "my_package.adapters:MyHarnessAdapter"
```

### 5. Testing and Live Validation Components

Verification runs across four complementary layers so offline determinism and real-world harness compatibility are checked separately.

| Testing component | What it verifies | How to run it |
| --- | --- | --- |
| Offline unit, adapter, and multi-hop suites (`tests/src/rehitch/` and `tests/fixtures/`) | All sixteen single-hop routes, all 64 two-hop chains, four-harness ring, signature redaction, WAL upserts, `step_type = 23` checkpoints, brain attachments, memory fences, rollback drills, and zero Unix-only standard-library imports; runs under `pytest-socket` blocking non-loopback traffic with hand-written port fakes and zero module patching | `pytest` |
| Derandomized Hypothesis property suites | Provenance XML round-trips without nesting, tool-prefix stability, settled turn boundaries, Linux, macOS, and Windows `file://` URI round-trips, provenance-invariant token estimation, and lossless facade translation (see [Keel's decision 0035. Test stated invariants with derandomized properties](docs/inherited/0035-test-stated-invariants-with-derandomized-properties.md)) | Included in `pytest` |
| Static, architecture, documentation, and edition gates | Ruff lint and credential advisory (`S105`, `S106`), `import-linter` Dependency Rule enforcement, strict `mypy`, documentation and docstring audit plus planted-defect selftest, edition cutter selftest, and cross-OS Continuous Integration on Linux, macOS, and Windows | `ruff check . && ruff check --select S105,S106 . && lint-imports && mypy src tests && python scripts/audit_docs.py && python scripts/audit_docs.py --selftest && python scripts/cut_edition.py --selftest` |
| Live host validation prompt suite ([docs/LIVE-VALIDATION.md](docs/LIVE-VALIDATION.md)) | Four harness-agnostic, OS-adaptive prompts for real installed CLIs on Windows, macOS, and Linux: Prompt 1 full end-to-end scorecard, Prompt 2 read-only schema-drift and compaction capture probe, Prompt 3 controlled A/B refusal ablation, and Prompt 4 two-stage scoped sandbox cleanup | Paste the target prompt from [docs/LIVE-VALIDATION.md](docs/LIVE-VALIDATION.md) into any installed coding harness inside an empty throwaway folder |

## Conventions

The project's conventions live in the rulebook, [docs/CONVENTIONS.md](docs/CONVENTIONS.md) and the documents it names. It holds the documentation system (a vendor-neutral [AGENTS.md](AGENTS.md) as the agent entry point and the single index of every document, [STATE.md](STATE.md) as the living project state, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the current map, and immutable decision records under [docs/decisions/](docs/decisions/) as the reasoning behind every settled choice), the docstring convention in its code-level section, and the rules for living documents, the rules for records and the prose law in the documents it names. Those files are normative and must not be modified; the rationale behind the system itself is recorded in the style's founding decision record, 0001.

The rulebook is owned at the style level. A project built from this template never changes it locally, and an improvement discovered while refactoring against the template is not kept as a private advantage; the project's `UPSTREAM.md` carries it back to the template as [AGENTS.md](AGENTS.md) describes, where it is verified and, if it holds, adopted for every project that follows the style.
