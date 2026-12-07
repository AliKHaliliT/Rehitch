# 0011. Project-slug and URI codecs verified across three operating systems

Question: [question 3](../QUESTIONS.md)

Status: Supported

Date: 2026-12-07

## Claim

Explicit forward project slugging (`claude_project_slug`), environment-aware OS store path resolution (`resolve_path_strings`), and RFC-compatible `file://` URI codecs (`path_to_file_uri` and `file_uri_to_path`) preserve working-directory identity across Linux, macOS, and Windows stores without importing Unix-only standard-library modules.

## Evidence

Observed in `arrows/rehitch at 395a0ffd4b8bb69a1015b980b33e4a8ef6bd41fa` under `pytest -q` (46 passed in 20.02s) and targeted suite runs at the same commit:

- `tests/src/rehitch/adapters/filesystem/test_os_paths.py`: `3 passed in 0.69s`, confirming `test_resolve_paths_across_linux_macos_and_windows` (default XDG, macOS `Application Support`, Windows `LOCALAPPDATA` and `APPDATA`, and explicit overrides), `test_uri_and_claude_slug_codecs`, and Hypothesis property test `test_property_file_uri_round_trips_posix_and_windows_drives` across 80 generated POSIX and Windows drive path segments.
- `tests/src/rehitch/test_package.py`: `test_no_module_imports_a_unix_only_stdlib_module` confirmed zero imports of `fcntl`, `termios`, `tty`, `curses`, `pwd`, `grp`, `resource`, or `posix` across all source modules under `src/rehitch/`.

figure pytest_total_passed: 46
figure os_paths_tests_passed: 3
figure file_uri_hypothesis_examples: 80

## Threats

The local measurement above ran on Linux using cross-platform matrix tables and pure string-level Windows and macOS path inputs (with native `macos-latest` and `windows-latest` execution covered by the `rehitch-os-matrix` CI job); network UNC shares outside standard Windows drive letters remain untested.
