# 0034. Find secrets in every export and redact on request

Status: Accepted
Date: 2026-12-27

## Context

A bundle is made to leave the machine, and a session repeats whatever a command printed or a file held, keys and passwords included. The bundle carried them without a word. The harm is to the user who shares a bundle in good faith. Whoever receives it can read every byte.

## Options considered

- Redact in every export. Rejected because a wrong match damages a session that only moves between two machines of one user.
- Redact inside the original files as well. Rejected because they hold records and a database that rehitch does not read in full, so nobody could promise that a secret is gone.
- Replace every string that looks random. Rejected because hashes and IDs look the same.
- Ask a model or a service. Rejected because the secret would leave the machine to be found.

## Decision

1. Every export looks for secrets and names their kinds and number, never their value. `--redact` puts a label in the place of each and leaves the original files out.
2. A secret is a value from a `.env` file of the workspace, a string of a known form, a value behind a name such as `password`, or an entry of the user's `redact` setting. Other strings that look random are counted and left.
3. The values of `.env` files are compared inside the process and written nowhere.

## Consequences

A redacted bundle is always the neutral copy, so it holds no reasoning signatures either. Paths, IDs, and attached files are not searched, and a secret in an image is not found. A name in front of a harmless value can cost that value. New forms of keys have to be added by hand.
