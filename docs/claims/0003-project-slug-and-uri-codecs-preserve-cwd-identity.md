# Project-slug and URI codecs preserve workspace identity across operating systems

Question: [question 3](../QUESTIONS.md)

Status: Superseded by 0007

Date: 2026-12-07

## Claim

Canonical forward slugging and bidirectional Windows/POSIX `file://` URI codecs maintain exact working-directory identity across Linux, macOS, and Windows stores without performing lossy reverse decoding of dashed directory names.

## Evidence

None.

## Threats

Windows paths carrying UNC shares, non-ASCII characters, or mixed slash conventions may exercise edge cases not hit by single-drive Windows and POSIX test fixtures unless property-tested across arbitrary segments.
