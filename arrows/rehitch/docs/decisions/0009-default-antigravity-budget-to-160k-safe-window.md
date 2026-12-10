# 0009. Default Antigravity context budget to 160k tokens

Status: Accepted
Date: 2026-12-10

## Context

`RehitchConfig` previously defaulted `antigravity` to `800_000` tokens on the assumption that Antigravity always runs 1M-context Gemini models. In practice, Antigravity lets users switch freely between 1M Gemini models and 200k models such as Claude or GPT-OSS, and the Antigravity SQLite step writer does not lock which model will run on resume. Defaulting to `800_000` created two gotchas. First, a 500k uncompacted session transferred into an Antigravity workspace configured for a 200k model exceeded that model's window on the first turn. Second, a 500k multi-compacted Claude session moved into Antigravity skipped Tier 2 active-window fitting because total tokens sat below `800_000`, dumping old pre-compaction turns into Antigravity instead of keeping only the latest LLM summary and active turns.

## Options considered

- Keep `800_000` as the Antigravity default and ask users running 200k models to pass `--max-tokens 160000`. Rejected because safe defaults should work without extra flags in routine transfers rather than surprising users when they switch models inside Antigravity.
- Uplift `antigravity` automatically to `800_000` whenever the source session used a `gemini-*` or `[1m]` model. Rejected because the target workspace in Antigravity can still be configured for a 200k model on resume, leaving the same surprise on cross-model workflows.

## Decision

Set `_DEFAULT_MAX_TOKENS_BY_HARNESS["antigravity"]` to `160_000` in `RehitchConfig`, matching Claude Code and OpenCode, with no automatic uplift for Antigravity in `_model_aware_budget`. Users who specifically want a larger uncompacted window on a 1M Gemini model in Antigravity remain able to pass `--max-tokens` on the CLI or customize `RehitchConfig(max_tokens_by_harness={"antigravity": ...})` in Python.

## Consequences

Transfers into Antigravity fit safely across every model Antigravity supports without requiring manual flags, and multi-compacted sessions above 160k total tokens use Tier 2 active-window fitting to carry the latest native compaction summary cleanly into Antigravity. Uncompacted sessions between 160k and 800k tokens targeting 1M Gemini in Antigravity now archive overflow by default unless the caller passes `--max-tokens`.
