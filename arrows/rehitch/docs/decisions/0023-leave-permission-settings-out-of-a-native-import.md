# 0023. Leave permission settings out of a native import

Status: Accepted
Date: 2026-12-23

## Context

A native import restores the files a harness wrote, and those record under which permissions the session ran. The import kept these fields. The question was whether they still mean anything once the session is resumed on another machine, with the resume command that rehitch prints.

## Evidence

The public sources and documentation of the harnesses were read on 2026-12-23. No harness was started.

| Harness | What a resume does with the recorded settings |
| --- | --- |
| Codex | `codex-rs/tui/src/resume_permissions.rs` lets the server "restore the destination task's saved settings" when the command names none. They come from `turn_context` records and `thread_settings_applied` events, and include the approval policy `never` and unrestricted access. A record without the required fields is skipped, and the configuration of the machine decides. |
| Claude Code | The page on sessions at code.claude.com says that `claude --resume` with a session ID restores the permission mode, except `bypassPermissions`. |
| OpenCode | `packages/core/src/session/transfer.ts` imports `info.permissions` as it stands. The rules of a session come after those of the user's agent, and the last matching rule wins. |
| Antigravity | Unknown, since its source is closed. Every step has a `permissions` column, which a transfer by rehitch leaves empty. |

A bundle could therefore make the assistant that continues a forged conversation run commands or edit files without asking.

## Options considered

- Keep settings that are stricter than the default. Rejected because each harness has its own vocabulary, which grows, and a value misread as strict would give access away.
- Write a strict setting in their place. Rejected because the user's own configuration would then lose to one that rehitch chose.
- Warn, and leave the settings in. Rejected because the resume command follows right below the warning.

## Decision

1. A native import leaves out what the files say about approvals, sandboxes, and permission modes. The configuration of the machine decides, as it does for a transfer.
2. Claude transcripts lose `permissionMode` and the records of type `permission-mode`. Codex rollouts lose the approval, sandbox, and profile fields in `turn_context` records and events. OpenCode sessions lose `permission` and `permissions`. Antigravity steps lose their `permissions` value.
3. The bundle itself still holds the fields, because an export copies the files as they are.

## Consequences

Somebody who moves a session between their own machines is asked again where the first machine had stopped asking. Codex skips the shortened records, so a resumed session also takes its model and reasoning effort from the configuration, as a transferred one does.

This covers the fields that the sources name today. A harness that starts to restore another setting from its files needs an entry here. What the conversation itself persuades the assistant to do is outside the reach of any check, which is why the README says to import only from people one trusts.
