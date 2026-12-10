# 0010. Estimate context tokens with a content-only offline heuristic

Status: Accepted
Date: 2026-12-10

## Context

Window fitting previously estimated each event's token cost by serializing the full Pydantic model with `model_dump_json()`, dividing UTF-8 byte length by 4, adding 8, and adding a flat 512 tokens per binary attachment. Benchmarking that estimator against OpenAI's real Byte-Pair Encoding (BPE) tokenizers (`o200k_base` and `cl100k_base`) exposed three defects. First, `model_dump_json()` included internal `provenance`, timestamp, and identifier fields that never reach a model's context window, adding roughly 83 phantom tokens per event and inflating chatty short-turn sessions by more than 500%. Second, dividing UTF-8 bytes by 4 undercounted structured JSON payloads by 25% and dense symbol-heavy code by 56%, letting JSON-heavy sessions slip past a 200k context window. Third, a fixed 512-token attachment constant undercounted high-resolution 1920x1080 screenshots that typically consume 1,100 to 1,600 vision tokens, while `_shrink_field_in_place` assumed 4 characters per token and failed to bring oversized English prose tool outputs inside budget in one pass.

## Evidence

Measured against `tiktoken` (`o200k_base` and `cl100k_base`, including 4 framing tokens for chat messages and 10 for tool exchanges) on synthetic and repository payloads from this tree before and after introducing `token_estimator.py`:

| Workload | Previous estimate | New estimate | `o200k_base` | New vs `o200k` | `cl100k_base` | New vs `cl100k` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Short English prompt (1 line) | 96 | 17 | 17 | +0.0% | 17 | +0.0% |
| Long English docs (`README.md`) | 2,965 | 2,567 | 2,480 | +3.5% | 2,483 | +3.4% |
| Python source (`window_fitter.py`) | 4,828 | 4,338 | 3,985 | +8.9% | 3,974 | +9.2% |
| Real git diff (repository commits) | 3,703 | 3,895 | 3,966 | -1.8% | 3,947 | -1.3% |
| Pytest output (74 tests) | 1,433 | 1,549 | 1,561 | -0.8% | 1,560 | -0.7% |
| Pretty-printed JSON (120 rows) | 6,744 | 9,145 | 9,021 | +1.4% | 9,021 | +1.4% |
| Minified JSON (250 rows) | 8,940 | 12,302 | 12,023 | +2.3% | 11,773 | +4.5% |
| Dense symbols / bitmask code | 3,324 | 7,208 | 7,634 | -5.6% | 7,634 | -5.6% |
| Persian prose (~10 KB UTF-8) | 3,854 | 3,795 | 2,455 | +54.6% | 6,165 | -38.4% |
| Chinese prose (~12 KB UTF-8) | 2,363 | 2,892 | 2,244 | +28.9% | 3,524 | -17.9% |
| Short prompt + 1 MB 1920x1080 PNG | 602 | 1,611 | 10 + image | 1,600 vision | 10 + image | 1,600 vision |
| Realistic coding session (44 events) | 57,600 | 51,648 | 48,918 | +5.6% | 48,616 | +6.2% |
| Chatty short-turn session (120 events) | 13,580 | 2,360 | 2,440 | -3.3% | 2,440 | -3.3% |
| Minified JSON session (40 events) | 180,590 | 246,240 | 240,660 | +2.3% | 235,660 | +4.5% |

Linear-time stress checks on 1 MB adversarial inputs completed in 3.2 ms for null bytes, 3.3 ms for spaces, 3.9 ms for punctuation, 4.9 ms for uppercase runs, and 177.4 ms for 1 MB of English prose.

## Options considered

- Keep `model_dump_json()` byte division. Rejected because internal provenance metadata inflated chatty sessions by +517% while JSON and dense symbols undercounted by 25% to 56%.
- Add `tiktoken` as a runtime dependency. Rejected because `tiktoken` fetches vocabulary files over HTTPS on first use unless bundled, requires compiled native wheels across Python 3.14 targets, and still only approximates Anthropic Claude and Google Gemini tokenizers.
- Call vendor `count_tokens` HTTP APIs or pull HuggingFace `transformers`. Rejected because network calls and API credentials violate Rehitch's local offline scope and heavy tokenizer stacks add disproportionate installation weight.

## Decision

Implement a zero-dependency, offline estimator in `src/rehitch/services/normalization/token_estimator.py` and wire `window_fitter.py` to use it.

1. Extract only model-visible text fields for every `TimelineEvent` variant, excluding `provenance`, timestamps, and internal identifiers, and add fixed message or tool framing tokens.
2. Score text with a linear-time BPE-inspired regular expression handling camelCase and snake_case words, 1-to-3-digit numeric runs, newline indentation, ASCII punctuation clusters, and script-weighted non-ASCII runs (extended Latin, alphabetic non-Latin scripts, and logographic or symbol codepoints).
3. Estimate inline raster image attachments (PNG, JPEG, GIF, and WebP) by decoding at most the leading 65,536 base64 characters to read pixel dimensions, scaling long edges above 1,568 pixels, dividing pixel area by 750, and clamping to `[256, 1600]`, with a 512-token fallback for non-image or undecodable payloads.
4. Scale middle-truncation character budgets in `_shrink_field_in_place` by each field's estimated characters-per-token density instead of assuming 4 characters per token.

## Consequences

Whole-session token estimates for realistic coding, chatty debugging, and JSON-heavy sessions land within -3.3% to +6.2% of both `o200k_base` and `cl100k_base` with zero new dependencies and zero network traffic, well inside the 20% headroom built into Rehitch's default budgets. Non-Latin prose remains an approximation because real vendor tokenizers diverge widely by vocabulary size on those scripts, and non-raster attachments continue using the 512-token fallback.
