# Changelog

## 0.1.0

The first release. It moves coding sessions between Claude Code, OpenAI Codex, Google Antigravity, and OpenCode, and between machines, without a network connection.

**Moving a session**

- `rehitch transfer` writes a session from any of the four harnesses into any other in the target's own format, reads the result back, and undoes everything if the two do not match. The source is never changed.
- Messages, tool calls with their output, attached files, subagent runs, plans, checklists, compactions, model switches, and workspace memories come along. A session that went through several harnesses comes home without nested marks or renamed tools.
- `--turns 10-20` starts a new session from a part of an old one, and `rehitch inspect --turns` numbers the turns.
- `--files` and a settings file choose which kinds of attached files move. A file that stays behind leaves a note.
- `--replace` retires the copy an earlier transfer made if nobody touched it, and keeps a backup. `rehitch clean` deletes old backups and unused archives.
- A session too long for the target is fitted without asking a model, and its full text goes into a local archive.

**Moving to another machine**

- `rehitch export` packs a session into one `.rehitch` file with a checksum for every part, and `rehitch import` opens it in the same harness or another one.
- Every export warns of keys and passwords it finds, and `--redact` replaces them by labels.
- `rehitch export --format atif` writes the Agent Trajectory Interchange Format 2.0 for tools that evaluate or train agents.

**Ways to use it**

- Commands with `--json`, a picker that opens when no command is given, a `/rehitch` command inside each harness, and a typed Python library.
- Install it from PyPI, or as a program that needs no Python on Windows, macOS, and Linux.

**Tested with** Claude Code 2.1, Codex 0.180.0, Antigravity 1.5 and 1.6, and OpenCode 2.6.7 on Windows. Linux and macOS run the same automated tests with synthetic sessions.
