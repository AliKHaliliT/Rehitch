# Boundary trimming and offline overflow archival pass post-write verification

Question: [question 4](../QUESTIONS.md)

Status: Superseded by 0008

Date: 2026-12-07

## Claim

Trimming incomplete trailing tool exchanges or dangling user prompts to the final settled turn with an explicit `InterruptedTurnEvent` and archiving overflow middle turns to local Markdown files keeps every written session valid under target read-back verification while preserving one hundred percent of evicted turns offline.

## Evidence

None.

## Threats

Extremely small custom token budgets may exceed pinned head, memory, and artifact sizes, and incomplete write verification must trigger deterministic filesystem and database rollback without leaving partial artifacts on disk.
