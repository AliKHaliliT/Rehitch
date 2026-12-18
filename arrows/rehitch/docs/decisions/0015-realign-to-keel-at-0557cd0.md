# 0015. Re-align to Keel at 0557cd0

Status: Accepted
Date: 2026-12-18

## Context

The Keel template in `My-Styles` moved from `f9f24a9841b5a296c237163befa5a9c940af6e33` to `0557cd075916c7e08e7779e610c9a3c2c6dfe27d`, updating `scripts/audit_docs.py` so its three record-immutability selftest proofs select only records already committed in `HEAD`. In the same pass, the owner requested moving the repository's single MIT `LICENSE` file to the host inquiry root per Quiver's arrow-hosting convention while adding the canonical `## License` section and open-source framing to `README.md`.

## Options considered

- Postpone re-alignment because no frozen rulebook Markdown file changed between `f9f24a9` and `0557cd0`. Refused because keeping `arrows/rehitch/` pinned in lockstep with the host inquiry brings in the staged-record `--selftest` fix immediately.
- Retain a duplicate `arrows/rehitch/LICENSE` file beside the host root `LICENSE`. Refused because Quiver's rulebook keeps `LICENSE` at the host root alone while an arrow lives inside its host repository, and `pyproject.toml` already declares `license = "MIT"` as a standard SPDX expression.

## Decision

Re-align `arrows/rehitch/` to Keel at `0557cd075916c7e08e7779e610c9a3c2c6dfe27d`, recopying `scripts/audit_docs.py` and the gained inherited record in the same change that updates `docs/UPSTREAM.md`, remove the duplicate arrow-local `LICENSE` line from `docs/ARCHITECTURE.md` now that `LICENSE` lives at the host root, and add the canonical one-line `## License` section to `README.md`.

Each record gained in `docs/inherited/` binds the tree as follows:

- [0150. Plant an immutability proof on a record the last commit holds](../inherited/0150-plant-an-immutability-proof-on-a-record-the-last-commit-holds.md) bound the immutability selftest proofs inside `scripts/audit_docs.py` so uncommitted records in the working tree or git index are skipped when choosing a landed record to mutate; recopied `scripts/audit_docs.py` and verified `python scripts/audit_docs.py --selftest` passes while this record is uncommitted.

## Consequences

`arrows/rehitch/` matches Keel at `0557cd075916c7e08e7779e610c9a3c2c6dfe27d`, `python scripts/audit_docs.py --selftest` runs cleanly before committing new decision records, `python -m build` continues building wheel and source distributions with `license = "MIT"`, and `docs/UPSTREAM.md` stays clear of open workarounds.
