# 0038. Judge a copy by its words and by the commands that run

Status: Accepted
Date: 2026-12-26

## Context

[0036. Replace an untouched copy and keep a backup](0036-replace-an-untouched-copy-and-keep-a-backup.md) leaves a copy alone that changed or that is open. A test with the real harnesses showed two mistakes. Codex 0.180.0 opens the file of a resumed session only when it writes, so a copy that was open on the screen was removed. Opening a conversation makes agy 1.6.4 clear its title, so a copy nobody had touched counted as changed.

## Options considered

- Keep every copy while any program of its harness runs. Rejected because editor extensions keep one running all day, so nothing would ever be replaced.
- Write a mark into the copy and look whether it moved. Rejected because it changes a session that can be open.
- Keep the title in the fingerprint and compare it apart. Rejected because a title says nothing about work done in the copy, and the backup holds it.

## Decision

1. A copy counts as open when the command line of any running program holds its ID. Every resume command does, the one Rehitch prints included. This is asked in addition to the checks of 0036, for all four harnesses.
2. The fingerprint leaves the title out.

## Consequences

A session picked from a list inside its harness has no ID on a command line. It is seen only if the harness holds the file, as Claude Code does with its list of running sessions. On Windows the question takes about two seconds, and it is asked only when a copy is about to be removed. A copy recorded before this change has a fingerprint with a title, so it counts as changed and stays.
