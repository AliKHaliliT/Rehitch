# 0008. Boundary trimming and offline overflow archival verified

Question: [question 4](../QUESTIONS.md)

Status: Supported

Date: 2026-12-07

## Claim

Deterministically trimming incomplete trailing tool calls or dangling prompts at the last settled turn boundary with an `InterruptedTurnEvent` marker, fitting oversized timelines offline by pinning turn zero, memories, latest artifacts per kind, and middle state switches while archiving the full transcript to local Markdown, and rolling back failed target writes preserves target session validity without data loss.

## Evidence

Observed in `arrows/rehitch at 6a5460bd89a9f52cb58312d6bd45ca2ebe1a28f9` under `.venv/bin/pytest -q` (44 passed in 19.05s) and targeted suite runs at the same commit:

- `tests/src/rehitch/services/normalization/test_turn_boundary.py`: `5 passed in 0.54s`, confirming settled-session preservation, incomplete tool-call trim with `InterruptedTurnEvent`, turn-zero `EmptyTimelineError`, active `/rehitch` turn exclusion (`excluded_rehitch_turn`), and Hypothesis property test `test_property_normalized_timeline_ends_on_settled_turn` across 50 generated state combinations.
- `tests/src/rehitch/services/normalization/test_window_fitter.py`: `2 passed in 0.40s`, confirming zero archive side effects on small sessions and complete Markdown archival of evicted middle turns while retaining `MemorySnapshotEvent`, middle `StateSwitchEvent`, summary `CompactionEvent`, and latest `ArtifactSnapshotEvent` per kind under a tight 500-token budget.
- `tests/src/rehitch/services/transfer/test_transfer_service.py`: `test_failed_verification_rolls_back_all_target_writes` confirmed byte-for-byte restoration of pre-existing backups and removal of newly created target files when post-write verification fails.

figure pytest_total_passed: 44
figure turn_boundary_tests_passed: 5
figure window_fitter_tests_passed: 2
figure turn_boundary_hypothesis_examples: 50

## Threats

Token budgets smaller than the combined pinned head, memory snapshots, and latest artifacts cannot be compressed further offline; read-back parity relies on each target adapter accurately validating structural invariants on disk.
