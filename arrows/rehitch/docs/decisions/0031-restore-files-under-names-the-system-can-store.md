# 0031. Restore files under names the system can store

Status: Accepted
Date: 2026-12-26

## Context

A bundle can hold a brain file or a Claude memory whose name is fine on the machine it comes from and not on the one it goes to. Windows refuses characters such as `?` and names such as `aux`, and neither Windows nor macOS tells `Plan.md` from `plan.md`. [0017. Refuse unsafe IDs, names, and network paths from a bundle](0017-refuse-unsafe-ids-names-and-network-paths-from-a-bundle.md) left that to the operating system, so one such file stopped the whole import and rolled it back.

## Options considered

- Leave the file out with a warning. Rejected because the content is lost although only its name is the problem.
- Refuse the import and name the canonical mode. Rejected because the neutral copy carries fewer files still.
- Rename such files on export already. Rejected because a move between two Linux machines would change names for no reason.

## Decision

1. A refused character becomes `_`, a device name gets a leading `_`, and a name that is taken gets `~2` and so on before its extension.
2. This happens on import and only where the system needs it. A name that is unsafe in the sense of record 0017 is still refused.

## Consequences

An import no longer fails over a name. A link in a conversation or in `MEMORY.md` to a file that was renamed does not lead to it any more.
