# 0013. Map native Antigravity CHECKPOINT protobuf steps

Status: Accepted
Date: 2026-12-16

## Context

Decision [0008](0008-fit-active-compaction-windows-and-bound-opencode-per-session.md) left native Antigravity `CHECKPOINT` protobuf support pending until a real compacted Antigravity SQLite conversation database was observed. Until then, `CompactionEvent` values targeting Antigravity fell back to inline `<rehitch-event kind="compaction">` XML blocks, and native compacted Antigravity databases reported zero compactions plus a spurious dangling `/compact` user turn.

## Evidence

Observed directly on Windows against `agy` 1.5.31 throwaway sandbox conversation `ca1b9fcb-f3ec-4d92-a2e4-723346239a7f` compacted via `agy --conversation <id> -p="/compact"`:

- `agy` appends `step_type = 23` (`CHECKPOINT`), `status = 3`, with `steps.metadata` mirrored in `step_payload.field_5` (carrying `field 1` created Timestamp, `field 8` completed Timestamp, and `field 20` step reference with `trajectory_type = 4` in `field 3`).
- `step_payload.field_30` holds the checkpoint payload, where `field 5` carries the UTF-8 `<summary>...</summary>` text, `field 12` holds the step index, `field 24 = 1` marks a manual `/compact` trigger, `field 27 = 0`, `field 28` and `field 29` hold 32-character hex identifiers, and repeated `field 30` messages carry prior user prompt strings in `field 1`.
- The preceding `step_type = 14` user step carries `field_19.field_2 = "/compact"` and a slash-command item naming `"compact"` under `field_19.field_3 -> field_2 -> field_27 -> field_1 -> field_1`.
- `trajectory_metadata_blob`, `gen_metadata`, `parent_references`, `battle_mode_infos`, and `trajectory_meta` stay unchanged after compaction.

## Options considered

- Keep encoding Antigravity compactions as inline `<rehitch-event kind="compaction">` XML text and parse only `step_type = 23` on read. Rejected because transferring compacted Claude or OpenCode sessions into Antigravity would still emit synthetic XML text instead of native `CHECKPOINT` steps.
- Add `"antigravity"` immediately to `_NATIVE_COMPACTION_REPLAY_TARGETS` alongside `"claude"` and `"opencode"` before measuring whether `agy` slices prompt tokens at a Rehitch-synthesized `step_type = 23` step. Rejected because unverified prompt slicing on a multi-compacted 500k session could overflow a 200k model; keeping Tier 2 archival active for oversized Antigravity inputs stays safe until live token-slicing is verified.

## Decision

Add bidirectional native `STEP_CHECKPOINT = 23` mapping in the Antigravity adapter and filter native `/compact` trigger steps on read.

1. In `antigravity/native_to_domain.py`, map `step_type = 23` (`step_payload.field_30`) to `CompactionEvent`, extracting `summary_text` (`field 5`), `auto = (field 24 != 1)`, `archive_path` from `Archive: ...` lines, and `timestamp` from `metadata` (`field 8` or `field 1`), while skipping pure `/compact` trigger user steps (`step_type = 14`).
2. In `antigravity/domain_to_native.py`, emit `CompactionEvent` values as native `step_type = 23` rows populating `field 5`, `field 12`, `field 24`, `field 27`, `field 28`, `field 29`, repeated `field 30` prior user prompts, and `field 1` / `field 8` / `field 20` metadata (including `trajectory_type = 4` in `step_ref.field_3`).
3. Keep legacy `<rehitch-event kind="compaction">` extraction working in user and assistant text steps for older Rehitch-written databases, and keep `_NATIVE_COMPACTION_REPLAY_TARGETS` unchanged at `{"claude", "opencode"}` until live `agy` prompt slicing on synthesized checkpoints is measured.

## Consequences

Native compacted Antigravity conversations inspect cleanly with `needs_boundary_trim = False` and transfer compactions natively to Claude and OpenCode, while Claude and OpenCode compactions materialize as native `step_type = 23` checkpoints in Antigravity databases without XML wrapper leakage. The Blocked entry for Antigravity `CHECKPOINT` mapping is cleared from `STATE.md`.
