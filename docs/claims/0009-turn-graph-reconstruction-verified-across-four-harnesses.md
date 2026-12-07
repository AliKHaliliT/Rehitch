# 0009. Turn-graph reconstruction verified across four harnesses

Question: [question 1](../QUESTIONS.md)

Status: Supported

Date: 2026-12-07

## Claim

Reconstructing active conversation graphs across Claude Code (`uuid` and `parentUuid` links with compaction back-edges) [anthropic2026], OpenAI Codex (dual `legacy` and ordinal-checked `paginated` streams) [openai2026], Google Antigravity (step-indexed protobuf payloads and SQLite WAL state) [google2026] [protobuf2026], and OpenCode (`session_v2` and legacy v1 tables read read-only with `parentID` subagent linking) [opencode2026] [sqlite2026] preserves exact conversational order across all sixteen pairwise routes.

## Evidence

Observed in `arrows/rehitch at 395a0ffd4b8bb69a1015b980b33e4a8ef6bd41fa` under `pytest -q` (46 passed in 20.02s) and targeted per-suite runs at the same commit:

- `tests/src/rehitch/adapters/harnesses/claude/test_claude_adapter.py`: `3 passed in 0.53s`, confirming compaction self-loop recovery without infinite recursion, cycle rejection via `CorruptSessionError`, exclusion of `ABANDONED_RETRY_TEXT` from branched retries, and subagent, task-list, plan, and memory preservation.
- `tests/src/rehitch/adapters/harnesses/codex/test_codex_adapter.py`: `1 passed in 0.44s`, confirming dual `legacy` and `paginated` stream parsing, ordinal-gap rejection via `CorruptSessionError`, subagent extraction, and bidirectional Claude-Codex conversion.
- `tests/src/rehitch/adapters/harnesses/antigravity/test_antigravity_adapter.py`: `4 passed in 2.11s`, confirming protobuf wire codec security bounds (group wire rejection, truncated varint rejection, field-count limit), live SQLite WAL step reads, conservative tool-name extraction, Jetski transcript discovery, brain and knowledge IO, CLI version gating, and rollback integrity.
- `tests/src/rehitch/adapters/harnesses/opencode/test_opencode_adapter.py`: `2 passed in 0.59s`, confirming read-only (`?mode=ro`) `session_v2` and legacy v1 SQLite parsing with zero SHA-256 mutation, child `parentID` subagent linking, and CLI and offline bundle round-trips.
- `tests/src/rehitch/services/transfer/test_transfer_service.py`: `6 passed in 14.88s`, with `test_all_sixteen_routes_preserve_chronological_provenance` confirming read-back verification and source-origin tracking across all sixteen (`4 x 4`) pairwise routes.

figure pytest_total_passed: 46
figure claude_adapter_tests_passed: 3
figure codex_adapter_tests_passed: 1
figure antigravity_adapter_tests_passed: 4
figure opencode_adapter_tests_passed: 2
figure single_hop_routes_verified: 16

## Threats

Format revisions in downstream harnesses outside the modeled fixture schemas could introduce unmodeled link fields, undocumented protobuf step numbers, or altered SQLite table layouts; explicit strict-parsing errors (`CorruptSessionError`, `UnsupportedVersionError`) bound silent corruption instead of guessing.
