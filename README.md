# Rehitch

An empirical engineering inquiry into high-fidelity, provenance-preserving local session portability across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode, paired with the [rehitch](arrows/rehitch/README.md) Python package and command-line interface (CLI) arrow that verifies every format claim offline.

Built from [Quiver](https://github.com/AliKHaliliT/My-Styles/tree/main/Quiver), the host template of the My-Styles family. The root inquiry layer holds the aim, four numbered format and fidelity questions, the bibliography, and the immutable claim ledger, while [arrows/rehitch/](arrows/rehitch/README.md) carries the Keel-style implementation under its own gate and conventions. Local session stores across Linux, macOS, and Windows are in scope; cloud and remote stores stay outside this inquiry.

## The Philosophy: Why Does This Exist?

Developers switch across local AI coding harnesses mid-task when hitting rate limits, changing models, or pairing one harness's planning workflow with another's execution tools [stackoverflow2026]. Existing solutions leave a sharp gap. Prompt-injection tools flatten rich histories into truncated Markdown briefings that discard replayable tool structure and native resume lineage. Native converters either drop non-native records such as subagents, artifacts, memories, and model switches, or maintain brittle pairwise tool tables across narrow harness pairs. Vendor-native imports focus on one-way onboarding or configuration files rather than symmetric session portability.

Rehitch thanks the open-source projects whose clean-room format work and continuation ideas inspired this inquiry, above all `session-migrate` [sessionmigrate2026] for multi-harness format engineering and `cli-continues` [clicontinues2026] for demonstrating practical cross-CLI handoff workflows. Comparing those projects alongside the wider open-source, commercial, vendor-native, and protocol landscape defines the exact gap Rehitch addresses.

### Field Landscape, Competitor Gaps, and Rehitch's Stance

| Ecosystem category | Representative work | Strengths | Open gaps for local cross-harness continuity | How Rehitch addresses them |
| --- | --- | --- | --- | --- |
| Prompt-injection and briefing tools | `cli-continues` [clicontinues2026] and Markdown handoff CLIs | Wide read-only harness support and low-friction Turn-0 summaries | Never write native resumable target stores; truncate history, flatten tool calls into text samples, and drop attachments and compaction checkpoints | Synthesizes native resumable stores across all sixteen ordered routes with full replayable tool exchanges, attachments, and native compactions |
| Native store converters | `session-migrate` [sessionmigrate2026], `casr` [casr2026], `opal-bridge` [opalbridge2026], `showagent` [showagent2026] | Direct target-store writes (`session-migrate` covers 18 harnesses; `opal-bridge` handles deep Claude and Codex translation) | `session-migrate` is Linux-only, hard-pinned to `agy` 1.1.16 and 1.4.12, requires stopping `agy`, and drops Antigravity compaction, images, subagents, memories, and artifacts; `casr` and `showagent` keep Antigravity read-only (`casr` also keeps OpenCode 1.x and 2.x read-only; `showagent` drops tool calls); `opal-bridge` spans two harnesses via pairwise tool tables | Runs on Windows, macOS, and Linux; writes Antigravity 1.5.x concurrently under SQLite write-ahead log (WAL) locks with native `CHECKPOINT` steps and brain Portable Network Graphics (PNG) round-trips; replaces pairwise tables with one self-unwrapping provenance grammar |
| Commercial continuity platforms | SpecStory [specstory2026] | Polished search, cloud cross-machine resume, and multi-target synthesis | Explicitly documents that it cannot synthesize Antigravity CLI stores; requires cloud sync for cross-machine workflows | Runs strictly offline on local stores with full Antigravity 1.5.x synthesis and zero cloud dependency |
| Vendor-native migration tools | Codex `/import` [openai2026], Claude Code `/import` [anthropic2026], Antigravity migration tools [google2026], OpenCode 2.0 transfer [opencode2026] | First-party reliability for onboarding or same-harness portability | Codex `/import` pulls up to 50 recent 30-day chats strictly one way into Codex; Claude `/import` and Antigravity migration tools copy configs and skills with zero chat transcripts; OpenCode export/import targets OpenCode alone | Supports symmetric bidirectional conversions and multi-hop return chains (`A -> B -> C -> A`) across all four harnesses |
| Open standards and protocols | Agent Client Protocol (ACP) [acp2026], Agent Host Protocol (AHP) [ahp2026], Agent Trajectory Interchange Format (ATIF) [atif2026] | Live editor remote procedure calls, same-host multi-device continuity, and standardized evaluation logging | ACP leaves disk persistence private to each agent; AHP attaches clients to one agent host rather than translating local stores; ATIF is one-way evaluation logging that no local harness resumes natively | Writes native disk formats each target CLI loads directly while keeping one canonical intermediate schema |

Rehitch combines two disciplines to close that gap. At the inquiry layer, every format hypothesis starts as a numbered question in [docs/QUESTIONS.md](docs/QUESTIONS.md) and enters [docs/claims/](docs/claims/) only through reproducible runs pinned to a host commit of [arrows/rehitch/](arrows/rehitch/). Inside the package arrow, five engineering advantages distinguish Rehitch from existing tools:

- **Cross-platform native Antigravity 1.5.x writing:** Runs on Windows, macOS, and Linux, updates `conversation_summaries.db` concurrently while `agy.exe` holds its WAL file open, populates `raw_summary` Protocol Buffers (protobuf) metadata, emits native `step_type = 23` `CHECKPOINT` compactions, and round-trips PNG attachments through confined brain storage.
- **Idempotent multi-hop provenance without pairwise tables:** Encodes non-native events inside one base64url Extensible Markup Language (XML) grammar and prefixes foreign tools deterministically so multi-hop chains (`A -> B -> C -> A`) never nest wrappers, stack prefixes, or duplicate memories and artifacts.
- **Rich ten-event-kind state plus live provider-safeguard hygiene:** Preserves turns, tool exchanges, subagents, plans, checklists, workspace memories, model switches, compactions, attachments, and interrupted-turn notices while stripping cryptographic signatures on every route and omitting foreign prose reasoning summaries by default when targeting Claude Code.
- **Settled turn-boundary trimming and offline three-tier compaction fitting:** Cuts active `/rehitch` prompts and open tool calls cleanly, passes multi-compacted sessions straight through to replay-capable targets when their active window fits, and archives true overflows to local Markdown without calling a Large Language Model (LLM).
- **Transactional rollback with mandatory read-back parity:** Writes through an atomic journal, verifies the written target by reading it back through the target adapter, and reverts every created file, backup, and SQLite row on mismatch.

## The Domain: Cross-Harness Session Portability

Moving an in-flight coding session across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode crosses four independent persistence designs and hard cryptographic boundaries.

### Field Boundaries: Recoverable, Restricted, and Impossible

Not everything inside a coding session can move across vendors. Distinguishing recoverable local state from provider-restricted or cryptographically impossible data sets an honest baseline for the field.

| Boundary class | Session data | Why it lands in this class | How Rehitch handles it |
| --- | --- | --- | --- |
| Recoverable natively or via provenance | User and assistant messages, tool calls and outputs, error flags, turn-graph order, subagents, plans, checklists, workspace memories, native compaction summaries, model switches, inline raster images, git branch, and workspace path | Stored in plaintext JavaScript Object Notation Lines (JSONL), SQLite tables, Markdown files, or unencrypted protobuf steps on local disk | Reconstructed into one canonical timeline and serialized natively or inside lossless `<rehitch-event>` envelopes |
| Provider-restricted or cold on transfer | Foreign prose reasoning summaries, provider prompt-cache prefixes, live background processes, and open terminal sessions | Anthropic's server-side `[reasoning_extraction]` safeguard refuses resumed Claude sessions carrying foreign prose reasoning summaries; prompt caches never cross providers; ephemeral operating system (OS) processes do not persist to disk | Omits foreign reasoning summaries by default when targeting Claude (overridable via `--include-reasoning`) while preserving them on other targets; transfers recorded command output only |
| Fundamentally impossible to transfer | Cryptographic reasoning signatures (Claude `thinking.signature`, Codex `encrypted_content`, Antigravity step field-14 binary blobs), Antigravity Desktop Integrated Development Environment (IDE) encrypted `.pb` trajectories, unpersisted server-only thinking text, cloud-only sessions, and exact offline cross-vendor token counts | Signed or encrypted with vendor-private server keys, never written in readable form locally, or governed by closed remote tokenizers | Strips cryptographic signatures on all sixteen routes and reports counts explicitly; leaves encrypted IDE `.pb` files and cloud stores outside offline local scope; estimates tokens with a calibrated offline heuristic |

### Harness Storage Layouts and Vendor Quirks

| Dimension | Claude Code [anthropic2026] | OpenAI Codex [openai2026] | Google Antigravity [google2026] [protobuf2026] | OpenCode [opencode2026] [sqlite2026] |
| --- | --- | --- | --- | --- |
| Local store layout | Parent-linked JSONL under `~/.claude/projects/<project-slug>/<uuid>.jsonl` | Dual `legacy` and ordinal-checked `paginated` JSONL rollouts under `~/.codex/sessions/YYYY/MM/DD/` | Per-conversation WAL SQLite `.db` files with protobuf `steps` under `~/.gemini/antigravity-cli/conversations/`, indexed by `conversation_summaries.db`, plus sibling Jetski `transcript.jsonl` | Shared SQLite database (`opencode.db`) across v1 and v2 tables; safe writes emit validated OpenCode 2.0 `SessionTransfer.Data` JSON bundles imported through the public CLI |
| Turn graph and compaction | Directed acyclic graph via `uuid` and `parentUuid` with abandoned retry branches, `compact_boundary` logical back-edges, `isCompactSummary` user records, and `/compact` local-command wrappers | Sequential `event_msg`, `response_item`, `turn_context`, and `update_plan` entries plus native `compacted` checkpoints | Integer `step_type` protobuf rows (`14` user, `15` planner, `132` tool result, `23` `CHECKPOINT` compaction with `<summary>` text and manual/auto flag) preceded by `/compact` trigger steps | Structured message and part records with native compaction parts; `opencode.db` is opened strictly read-only (`?mode=ro`) with per-session byte and record caps |
| Subagents and artifacts | Sidecar `subagents/agent-*.jsonl` files, `todos/*.json` checklists, and `~/.claude/plans/*.md` plan files | Sibling subagent rollout streams and `update_plan` checklists | Session-scoped Markdown under `~/.gemini/antigravity/brain/<id>/` (`implementation_plan.md`, `task.md`, `walkthrough.md`, falling back to latest `.resolved*` files) | Child sessions linked via `parentID` inside `opencode.db` and v2 transfer bundles |
| Native memory model | Per-project `~/.claude/projects/<slug>/memory/MEMORY.md` (auto-loaded, 200-line / 24 KB ceiling) plus topic `.md` files with YAML frontmatter (top-level or nested `metadata.type`) | Single global `~/.codex/memories/MEMORY.md` shared across all repositories | Global read-only `~/.gemini/antigravity/knowledge/*` items matched by workspace Uniform Resource Identifier (URI), plus session-scoped `brain/<id>/imported_memories.md` | No dedicated native project memory file; memories travel inline inside transferred sessions |
| Attachments and safeguards | Inline base64 image blocks in messages and `tool_result`; signed `thinking` blocks and Anthropic `[reasoning_extraction]` refusal on foreign reasoning summaries | Inline image blocks; encrypted `encrypted_content` reasoning blobs | Text-only protobuf steps paired with confined `brain/<id>/attachments/` files and `[rehitch-attachment ...]` markers; opaque planner `field 14` binary signatures | Inline media parts inside `SessionTransfer.Data` bundles; provider-specific reasoning metadata |
| Version guard and concurrency | Forward cross-OS project slugs (`D--...` on Windows, `-...` on Linux and macOS) | Standard JSONL rollout writes | Release-family guard accepts `agy` `1.1.x`, `1.4.x`, and `1.5.x` (rejects untested minor or major jumps unless `--allow-untested-cli`); updates `conversation_summaries.db` in place via `BEGIN IMMEDIATE` WAL transactions so Windows transfers run while `agy.exe` stays open | Release-family guard accepts `opencode` `2.0.x` (rejects untested families unless `--allow-untested-cli`); supports standalone `--output-bundle` offline |

### Runtime Scenarios Inside the Package Arrow

The [rehitch](arrows/rehitch/README.md) arrow handles six core transfer scenarios deterministically and offline:

- **Sessions and multi-hop chains (`A -> B`, `A -> B -> A`, `A -> B -> C -> D -> A`):** Every read unwraps existing `<rehitch-origin>` and `<rehitch-event>` wrappers and decodes `rehitch__<source>__<tool>` identifiers before re-emitting for the next target. Returning to `A` after zero edits or after real edits in `B` produces one flat `<rehitch-origin v="1">` hop chain with zero nested tags, restores native `A` tool names for work authored in `A`, retains single-level `rehitch__B__*` prefixes for edits authored in `B`, keeps pre-switch and post-switch model attribution plus `gitBranch`, and prevents duplicate memories or artifacts. Branched Claude `uuid` trees drop abandoned retries, and crash-truncated trailing JSONL lines normalize cleanly on read.
- **Tool calls, errors, and giant single-turn outputs:** Tool calls replay natively without pairwise tables. Cross-harness tools take `rehitch__<source>__<tool>` bounded to 64 API-safe characters; names needing sanitization or length truncation gain a 6-character SHA-256 suffix plus a `[rehitch-tool-meta: <base64url>]` first-line output header so later reads recover the exact original identifier. Error flags (`is_error`) survive intact, and oversized single-turn tool outputs archive verbatim to local Markdown while keeping a bounded inline excerpt.
- **Memory files without and with `--sync-memories`:** Without `--sync-memories`, Claude and Codex native `MEMORY.md` files stay byte-identical while workspace memories travel inside the session as `<rehitch-event kind="memory_snapshot">` blocks (Antigravity writes only session-scoped `brain/<id>/imported_memories.md` and never mutates global `knowledge/`). With `--sync-memories`, plain readable Markdown writes inside managed `<!-- rehitch:begin ... -->` and `<!-- rehitch:end -->` fences, preserving existing user notes, enforcing Unix line-feed endings, respecting Claude's 195-line / 24 KB safe ceiling, isolating Codex entries by workspace `cwd`, and deduplicating identical `MEMORY.md` bodies across multi-hop transfers.
- **Interrupted turns and `/compact` wrappers:** `--exclude-current-turn` removes an active trailing `/rehitch` turn, while every transfer trims unfinished trailing `tool_use` calls or unanswered user prompts to the last settled conversational turn with an explicit `InterruptedTurnEvent` warning. Pure native `/compact` trigger records in Claude and Antigravity filter cleanly without producing false dangling-turn markers.
- **CLI version guards, concurrency, and transactional rollback:** Release-family guards accept patch auto-updates inside tested minor series (`agy` `1.1.x`, `1.4.x`, `1.5.x`; `opencode` `2.0.x`) and fail closed with zero writes on untested minor or major versions unless `--allow-untested-cli` is supplied. Antigravity summary updates run inside WAL-safe `BEGIN IMMEDIATE` SQLite transactions so concurrent Windows transfers succeed while `agy.exe` is running, and `FileTransactionJournal` rolls back created files, backups, and SQLite rows whenever write or read-back parity fails.
- **Context windows, three-tier compaction fitting, and offline token estimation:** Default target budgets are `160,000` tokens for Claude Code, Antigravity, and OpenCode, and `220,000` tokens for Codex (leaving 20% headroom below standard 200k and 272k windows). Explicit `[1m]` models on Claude and OpenCode and `gemini-` models on OpenCode uplift automatically to `800,000`; Antigravity stays at `160,000` by default to remain safe across both 200k and 1M models unless overridden with `--max-tokens`. A zero-dependency content-only estimator scores model-visible text with Byte-Pair Encoding patterns (ignoring internal provenance metadata) and sizes PNG, JPEG, GIF, and WebP attachments from raster header dimensions clamped to `[256, 1600]` tokens rather than raw base64 bytes.

| Session and budget scenario | Condition | Behavior in `arrows/rehitch/` | Overflow archive written? |
| --- | --- | --- | --- |
| Within budget | Total estimated tokens fit `max_tokens` | Emits the complete canonical timeline verbatim with native compactions intact | No |
| Tier 1: Multi-compacted session (even > 1M total) to `claude` or `opencode` | Active tokens from the latest `CompactionEvent` onward fit `max_tokens` | Passes the full multi-compaction timeline through natively | No |
| Tier 2: Multi-compacted session to `codex` or `antigravity` | Total tokens exceed `max_tokens`, while Turn 0 + pinned state + latest native compaction summary + active slice fit `max_tokens` | Archives pre-boundary epochs to local Markdown and preserves Turn 0, pinned memories and artifacts, the source's latest LLM compaction summary with archive link, and the active slice | Yes |
| Tier 3: Large uncompacted session or active-slice overflow | Active turns alone exceed `max_tokens` | Archives the complete transcript to local Markdown, preserves Turn 0, pinned memories, latest artifacts per kind, middle state switches, a compaction summary combining any prior LLM summary with the archive path, and newest turns up to 65% of budget | Yes |
| Oversized single-turn dump | Kept turns alone still exceed `max_tokens` | Archives the full transcript verbatim and middle-truncates the oversized field inline using its estimated characters-per-token density | Yes |

### Rehitch Terminology

| Term or marker | Role and definition |
| --- | --- |
| Canonical Timeline | Ordered stream of ten immutable domain event kinds: `user_message`, `assistant_message`, `tool_exchange`, `reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `compaction`, and `interrupted_turn` |
| `<rehitch-origin v="1" meta="...">` | Turn-0 provenance header storing the flat base64url JSON `OriginStamp` hop chain plus concise target-model guidance [ietf2006] [ietf2017] |
| `<rehitch-event v="1" kind="..." meta="...">` | Inline wrapper carrying one non-native event at its exact `turn_index`, pairing escaped readable prose with canonical base64url JSON metadata |
| `rehitch__<source>__<tool>` | Deterministic foreign tool identifier that unwraps back to its native name when returning to `<source>` without pairwise translation tables |
| `[rehitch-tool-meta: <base64url>]` | Optional first-line tool output header emitted when a foreign tool name needed 64-character truncation or character sanitization |
| `[rehitch-attachment ...]` | Confined Antigravity step marker pointing to a decoded binary file inside `brain/<session_id>/attachments/` with symlink and traversal rejection |
| `<!-- rehitch:begin ... -->` / `<!-- rehitch:end -->` | Managed Markdown fence isolating synced memories inside `MEMORY.md` without overwriting user-authored notes |
| `<!-- managed-by: rehitch-skill-v1 -->` | Ownership sentinel written inside `/rehitch` `SKILL.md` files by `rehitch init` so unmanaged user skills stay untouched |
| Settled Turn Boundary | Last complete user-and-assistant exchange with no dangling prompt or open `tool_use` call |
| Active Window | Model-visible estimated tokens from the latest `CompactionEvent` onward, separate from total file tokens across earlier compacted epochs |
| Overflow Archive | Local Markdown transcript at `<REHITCH_DATA_HOME>/archives/<id>-overflow.md` written whenever Tier 2, Tier 3, or oversized-turn fitting runs |
| `FileTransactionJournal` | Atomic multi-file and SQLite row-level transaction journal rolled back byte for byte whenever write or read-back parity fails |
| Read-Back Parity | Mandatory post-write verification that reads the emitted target store back through the target adapter before committing |
| Release-Family Guard | CLI compatibility check accepting patch updates within tested `major.minor.x` families (`agy` `1.1.x`, `1.4.x`, `1.5.x`; `opencode` `2.0.x`) and blocking untested minor or major jumps unless `--allow-untested-cli` is set |
| Metadata Catalog | Incremental SQLite index (`catalog.db`) keyed by `(mtime_ns, byte_size)` storing session metadata without message bodies |

### Research Findings, Live-Testing Realizations, and Open Limitations

Empirical studies on mid-trajectory coding-agent handoffs both justify local session portability and define its tradeoffs. `Handoff Debt` [kc2026] reports that context-bearing handoffs cut successor agent events by 20% to 59% and prompt tokens by 42% to 63% compared with repository-only takeovers. `The Handoff Tax` [ganz2026] shows across 58,000 SWE-bench runs that trajectory transfer is directionally asymmetric. Preserving full trajectories helps strong-to-weak model downshifts, while weak-to-strong escalations can perform better when noisy weak-model history is compacted. Switch-matrix evaluations [khraishi2026] further confirm measurable directional drift when switching models mid-conversation, motivating explicit model-switch records and strict provider-artifact hygiene.

At the inquiry layer, four Supported claims in [docs/claims/](docs/claims/) record deterministic offline verification across turn-graph reconstruction, multi-hop XML provenance, three-OS path and URI codecs, and offline boundary and overflow handling. Inside the [rehitch](arrows/rehitch/README.md) package arrow, live cross-harness validation on Windows against real Claude Code and Antigravity binaries drives four production safeguards documented in the arrow's decision records. Those safeguards cover default omission of foreign reasoning summaries on Claude targets against Anthropic's `[reasoning_extraction]` safeguard, concurrent WAL-safe `conversation_summaries.db` upserts with `raw_summary` protobuf encoding and brain attachments, native `step_type = 23` `CHECKPOINT` mapping, and minor release-family CLI guards.

Open limitations remain stated explicitly across the inquiry and the package arrow:

- **Offline-only verification on Codex and OpenCode:** Live binary validation covers Claude Code and Antigravity, while Codex and OpenCode rest on offline synthetic fixtures and documented schemas until verified against installed binaries.
- **Codex sidebar registration (`state_5.sqlite`):** Emitted Codex sessions write standard rollout JSONL files resumable with `codex resume <id>` and do not yet insert rows into Codex's `state_5.sqlite` or `session_index.jsonl` UI picker tables.
- **Antigravity synthetic-checkpoint prompt slicing:** Native `step_type = 23` checkpoints round-trip cleanly, while oversized multi-compacted transfers into Antigravity still use Tier 2 archival until live `agy` prompt slicing on synthetic checkpoints is measured.
- **Antigravity Desktop IDE `.pb` files:** Encrypted Desktop IDE trajectories cannot be decoded offline from disk; support covers Antigravity CLI SQLite stores and sibling Jetski `transcript.jsonl` transcripts.
- **Offline token estimation variance:** English prose, code, and JSON sit within `-3.3%` to `+6.2%` of `o200k_base` and `cl100k_base` offline, whereas non-Latin scripts diverge more widely across vendor tokenizers and non-raster attachments fall back to 512 tokens.
- **Permanent local scope and open directions:** Cloud and cross-machine sync stay outside scope. Optional capabilities such as direction-aware compact handoff modes informed by [ganz2026], turn-level branching, incremental delta transfers, Model Context Protocol server exposure, and automated secret redaction remain open future work.

## Core Architectural Pillars

Rehitch keeps Quiver's claim chain and strict jurisdiction split between the inquiry layer and the hosted arrow; [the map](docs/ARCHITECTURE.md) has the detail.

1. **The claim chain.** Four numbered questions in [docs/QUESTIONS.md](docs/QUESTIONS.md) decompose into immutable conjectures and Supported claims in [docs/claims/](docs/claims/), each quoting full measured outputs pinned to the host commit of `arrows/rehitch/` that produced them.
2. **Arrows under their own law.** The converter package lives whole under [arrows/rehitch/](arrows/rehitch/README.md) as a complete Keel arrow governed by its own `import-linter` contracts, strict `mypy`, offline `pytest`, and `arrows/rehitch/scripts/audit_docs.py` gate, linked only through [docs/arrows/rehitch.md](docs/arrows/rehitch.md).
3. **One provenance grammar, zero pairwise tables.** All sixteen ordered routes pass through one canonical domain timeline, base64url-backed `<rehitch-origin>` / `<rehitch-event>` envelopes, and prefixed foreign tool names rather than pairwise mappers.
4. **Offline deterministic verification.** Every route, two-hop chain, 3-OS codec property, overflow archive, and failed-write rollback runs offline under `pytest-socket` with zero network access and zero module monkeypatching.

## Project Structure

```text
Rehitch/
  AGENTS.md              The entry point, its commands, and the documentation index.
  STATE.md               What is in flight, queued, deferred, or blocked.
  docs/
    QUESTIONS.md         The aim, the four numbered questions, and their claims.
    ARCHITECTURE.md      The map of the inquiry and its rooms.
    BIBLIOGRAPHY.md      Every consulted specification and reference, cited by key.
    CONVENTIONS.md       The frozen documentation rulebook.
    LIVING.md            The rulebook's rules for living documents.
    RECORDS.md           The rulebook's rules for records.
    REVIEWS.md           The rulebook's rules for review records and logs.
    SOURCES.md           The rulebook's rules for the bibliography.
    PROSE.md             The prose law.
    RULES.md             The hard rules of the tree.
    CONDUCT.md           The hard rules of conduct.
    LANDING.md           The hard rules of landing.
    GATE.md              The delivery gate.
    PASSES.md            Running a review pass.
    METHOD.md            The method of a pass bound to this field.
    FOLD.md              The method of a pass, checks to record.
    ADOPTION.md          Adopting this style and re-aligning.
    REPORTING.md         The upstream report.
    EDITIONS.md          Public edition tiers and rules.
    INVARIANTS.md        What must stay true about the inquiry layer, each claim with its holder and rung.
    BASELINE.md          The repository baseline.
    UPSTREAM.md          The upstream Quiver alignment pin and open items.
    decisions/           This inquiry's own immutable decision records.
    inherited/           Quiver's decision records, carried whole and byte-identical at the pin.
    claims/              Immutable claim records holding the inquiry's verified knowledge.
    arrows/              One living manifest per arrow.
  arrows/
    rehitch/             A Keel-style Python package and CLI arrow, whole and under Keel's law.
  edition/
    overlay/             Files laid over a cut hand-made edition.
  scripts/
    audit_inquiry.py     The mechanical half of the inquiry rules, with a selftest.
    cut_edition.py       The edition tool, which cuts the tree a public repository receives.
```

## Key Features

- **Traceable empirical claims:** Every Supported claim quotes measured outputs and pins the exact host commit of `arrows/rehitch/`, verified mechanically against git history in [0009. Turn-graph reconstruction verified across four harnesses](docs/claims/0009-turn-graph-reconstruction-verified-across-four-harnesses.md), [0010. XML provenance round-trips verified across multi-hop chains](docs/claims/0010-xml-provenance-round-trips-verified-across-multi-hop-chains.md), [0011. Project-slug and URI codecs verified across three operating systems](docs/claims/0011-project-slug-and-uri-codecs-verified-across-three-oses.md), and [0012. Boundary trimming and offline overflow archival verified](docs/claims/0012-boundary-trim-and-overflow-archival-verified-offline.md).
- **Full four-harness local coverage:** Bidirectional local transfer across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode, including native Antigravity 1.5.x WAL summary upserts, `step_type = 23` `CHECKPOINT` steps, confined brain PNG round-trips, and OpenCode 2.0 `SessionTransfer.Data` bundles.
- **Provider-safe provenance and rollback:** Cryptographic signature stripping on every route, default Claude foreign-reasoning omission, transactional multi-file and SQLite row-level rollback on read-back mismatch, and offline three-tier compaction fitting.
- **Cross-platform Python package and CLI:** Interactive session picker (`rehitch`), scriptable `--json` subcommands, fenced `--sync-memories` support, incremental SQLite metadata catalog, and sentinel-guarded `/rehitch` skill installer.
- **Two-tier mechanical governance:** Independent inquiry (`scripts/audit_inquiry.py`) and package (`arrows/rehitch/scripts/audit_docs.py`) gates enforce structure, alignment, encoding, docstrings, import layers, and strict typing across Linux, macOS, and Windows Continuous Integration.

## Getting Started

### 1. Audit the Inquiry Layer

```bash
# Audit the inquiry layer (documents, claims, citations, pins, and alignment).
python scripts/audit_inquiry.py

# Prove the inquiry audit's own rules against planted defects.
python scripts/audit_inquiry.py --selftest

# Prove the public edition cutter against synthetic tiers and silent versions.
python scripts/cut_edition.py --selftest
```

### 2. Install and Run the Package Arrow

```bash
# Work the rehitch package arrow under its own law (Python 3.14+).
cd arrows/rehitch
python -m venv .venv
source .venv/bin/activate  # On Windows use: .venv\Scripts\activate
pip install -e .
pip install --group dev

# Run the package gate and inspect detected harnesses.
pytest && ruff check . && lint-imports && mypy src tests && python scripts/audit_docs.py
rehitch providers --json
```

### 3. Testing and Validation Components

Rehitch separates inquiry governance checks, deterministic offline package verification, and real-binary live validation across five distinct components.

| Component | Scope and guarantees | Entry point |
| --- | --- | --- |
| Inquiry audit and selftest | Checks living documents, question-to-claim links, citation resolution, bibliography standings, stale pins, alignment, encoding, em-dash budgets, and planted-defect self-proof | `python scripts/audit_inquiry.py` and `python scripts/audit_inquiry.py --selftest` |
| Edition cutter selftest | Proves public edition tiers and `--silent` style-free cuts from synthetic trees | `python scripts/cut_edition.py --selftest` and `python arrows/rehitch/scripts/cut_edition.py --selftest` |
| Offline package unit, fixture, and property suites | Covers all sixteen routes, 64 two-hop chains, four-harness ring, 3-OS codecs, WAL upserts, checkpoints, attachments, memory fences, rollback, and derandomized Hypothesis properties under `pytest-socket` with zero module patching | `pytest` inside `arrows/rehitch/` |
| Package static, architecture, and docs gates | Enforces Ruff lint and credential advisory (`S105`, `S106`), `import-linter` Dependency Rule, strict `mypy`, `audit_docs.py` plus `--selftest`, and cross-OS Linux, macOS, and Windows workflows | `ruff check . && lint-imports && mypy src tests && python scripts/audit_docs.py --selftest` inside `arrows/rehitch/` |
| Live host validation prompt suite | Harness-agnostic, OS-adaptive prompts exercising real installed CLIs (end-to-end scorecard, read-only schema-drift and compaction probe, controlled A/B refusal ablation, and two-stage scoped sandbox cleanup) | [arrows/rehitch/docs/LIVE-VALIDATION.md](arrows/rehitch/docs/LIVE-VALIDATION.md) |

## Conventions

The project's conventions live in the rulebook, [docs/CONVENTIONS.md](docs/CONVENTIONS.md) and the documents it names. It holds the documentation system (a vendor-neutral [AGENTS.md](AGENTS.md) as the agent entry point and the single index of every document, [STATE.md](STATE.md) as the living project state, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the current map, and immutable records under [docs/decisions/](docs/decisions/) and [docs/claims/](docs/claims/) as the reasoning and the knowledge behind every settled choice), the claim rules with their pins and figures, the pass rules and the prose law in the documents it names. Those files are normative and must not be modified; the rationale behind the system itself is recorded in the style's founding decision record, 0001.

The rulebook is owned at the style level. A project built from this template never changes it locally, and an improvement discovered while refactoring against the template is not kept as a private advantage; the project's `UPSTREAM.md` carries it back to the template as [AGENTS.md](AGENTS.md) describes, where it is verified and, if it holds, adopted for every project that follows the style.
