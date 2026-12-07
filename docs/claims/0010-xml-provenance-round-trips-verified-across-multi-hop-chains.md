# 0010. XML provenance round-trips verified across multi-hop chains

Question: [question 2](../QUESTIONS.md)

Status: Supported

Date: 2026-12-07

## Claim

Encoding non-native events (`reasoning_summary`, `state_switch`, `subagent_run`, `artifact_snapshot`, `memory_snapshot`, `interrupted_turn`) inside base64url JSON `<rehitch-origin>` and `<rehitch-event>` XML blocks [ietf2006] [ietf2017] while naming foreign tool calls `rehitch__<src>__<tool>` preserves complete provenance without duplicate wrapper nesting or prefix stacking across multi-hop conversion chains and strips cryptographic reasoning signatures on every route.

## Evidence

Observed in `arrows/rehitch at 395a0ffd4b8bb69a1015b980b33e4a8ef6bd41fa` under `pytest -q` (46 passed in 20.02s) and targeted suite runs at the same commit:

- `tests/src/rehitch/services/formatting/test_provenance_formatter.py`: `4 passed in 0.81s`, confirming property-based round-tripping (`test_property_rehitch_blocks_round_trip_without_nesting`), all domain event variant round-trips, and property-based tool-prefix stability (`test_property_tool_names_preserve_origin_without_prefix_stacking`).
- `tests/src/rehitch/services/transfer/test_transfer_service.py`: `6 passed in 14.88s`, confirming `test_all_sixteen_routes_strip_cryptographic_signatures` (zero occurrences of all five provider secret sentinels in raw target bytes across 16 routes) and `test_multi_hop_chains_preserve_origin_without_nesting` across all sixty-four two-hop chains (`4 x 4 x 4`) plus the full four-harness ring (`antigravity -> claude -> codex -> opencode`) with zero leftover `<rehitch-origin>` or `<rehitch-event>` wrappers in unwrapped user or assistant messages and zero stacked `rehitch__<src>__rehitch__` tool names.

figure pytest_total_passed: 46
figure provenance_formatter_tests_passed: 4
figure transfer_service_tests_passed: 6
figure two_hop_chains_verified: 64
figure signature_redaction_routes_verified: 16

## Threats

A downstream harness that escapes, strips, or rewrites XML-like tags in stored assistant responses could prevent lossless attribute extraction on a later hop; keeping XML attributes limited to base64url characters and preserving hash-backed metadata lines bounds ambiguity.
