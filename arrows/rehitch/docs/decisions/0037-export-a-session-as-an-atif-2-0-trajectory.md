# 0037. Export a session as an ATIF 2.0 trajectory

Status: Accepted
Date: 2026-12-26

## Context

Tools that evaluate or train agents read sessions in the Agent Trajectory Interchange Format (ATIF). A `.rehitch` bundle holds the same content in a form only Rehitch reads. [ATIF 2.0](https://atif.harborframework.com/spec/v2.0.md) was released on 2026-12-18 and supersedes 1.8. It knows documents, compactions, and subagents that 1.8 has no place for, and its project offers a converter in both directions.

## Options considered

- Write ATIF 1.8. Rejected because its project calls that line legacy and stops writing it by default in April 2027.
- Write both versions. Rejected because the converter exists, and a second writer would have to follow the same changes.
- Write the stream of events instead of the finished document. Rejected because a stored session is finished, and the events would only have to be folded again.
- Use the ATIF library. Rejected because it would add a dependency for one output format.

## Decision

1. `rehitch export --format atif` writes the `trajectories` document of ATIF 2.0. A session without attached files becomes `.atif.jsonl`. One with files becomes `.atif.tar.zst`, which holds the files under their SHA-256 digests. An output name with one of the two endings overrules the choice.
2. Everything between two answers of the model is one step. An answer after a tool result opens the next step, and so does a call that starts after a result came in. Calls that overlap stay in one step.
3. A subagent run becomes a trajectory of its own below the session. A compaction becomes a `system` step that names the steps it replaces.
4. Plans, memories, and switches of the mode have no place in ATIF, so each becomes an `extension` record under Rehitch's own name.
5. What the session does not say is left out. That covers token counts, costs, and the reason a step ended.
6. The search for secrets, `--redact`, `--turns`, `--no-memories`, and `--exclude-current-turn` work as they do for a bundle.

## Consequences

The output was checked against the published JSON Schema for sessions of all four harnesses. The schema is not part of the test suite, which checks the rules above. The border between two steps is read from times and order, because the neutral form does not keep the vendor's message IDs, so two answers without a tool result between them become one step. No harness resumes the file and `rehitch import` does not read it. Tools that read only ATIF 1.8 need the converter first.
