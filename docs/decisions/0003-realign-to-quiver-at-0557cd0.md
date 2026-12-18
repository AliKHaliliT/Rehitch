# 0003. Re-align to Quiver at 0557cd0 and place MIT license at root

Status: Accepted
Date: 2026-12-18

## Context

The Quiver template in `My-Styles` moved from `f9f24a9841b5a296c237163befa5a9c940af6e33` to `0557cd075916c7e08e7779e610c9a3c2c6dfe27d`. That range redrew the host `README.md` project structure as a condensed box-drawing tree matching the artifact seats so cut editions drop withheld workshop entries cleanly, added the design style's watched-path row to the stale-pin scan, and restricted immutability selftest plants to records already present in `HEAD`. At the same time, the owner requested placing the repository's MIT `LICENSE` and `## License` section according to the style rules while reframing `README.md` in an open-source engineering voice.

## Options considered

- Keep the old indentation-only `Project Structure` block in `README.md` while re-aligning the audit alone. Refused because `scripts/cut_edition.py` parses drawn trees by box-drawing branches and leaves an indentation-only tree intact in `hand-made` cuts, exposing withheld workshop files.
- Duplicate `LICENSE` at both the inquiry root and `arrows/rehitch/LICENSE`. Refused by [0005. An arrow is a full adaptation of its style](../inherited/0005-an-arrow-is-a-full-adaptation-of-its-style.md), which keeps `LICENSE` at the host root alone until an arrow is extracted to stand on its own.

## Decision

Re-align the inquiry layer to Quiver at `0557cd075916c7e08e7779e610c9a3c2c6dfe27d`, recopying `scripts/audit_inquiry.py` and the two gained inherited records in the same change that updates `docs/UPSTREAM.md`, move the repository's MIT `LICENSE` to the host root with the canonical `## License` section in `README.md`, and adopt Quiver's condensed box-drawing `Project Structure` tree.

Each record gained in `docs/inherited/` binds the tree as follows:

- [0145. Give a design arrow its row in the stale-pin scan](../inherited/0145-give-a-design-arrow-its-row-in-the-stale-pin-scan.md) bound `scripts/audit_inquiry.py` by adding the Loft design style's watched paths to the stale-pin scan; recopied `scripts/audit_inquiry.py`, with no manifest change required because this inquiry hosts only the Keel package arrow `arrows/rehitch/`.
- [0146. Plant an immutability proof on a record the last commit holds](../inherited/0146-plant-an-immutability-proof-on-a-record-the-last-commit-holds.md) bound the immutability selftest proofs inside `scripts/audit_inquiry.py` so staged uncommitted records such as this re-alignment record are never picked as immutability targets during `--selftest`; recopied `scripts/audit_inquiry.py` and verified `python scripts/audit_inquiry.py --selftest` passes over the uncommitted re-alignment tree.

## Consequences

`scripts/audit_inquiry.py` matches Quiver at `0557cd075916c7e08e7779e610c9a3c2c6dfe27d`, `--selftest` runs cleanly even while new decision or claim records sit staged or uncommitted, `scripts/cut_edition.py` finds `LICENSE` at the host root and trims withheld workshop entries from the root `Project Structure` tree, and no open items remain in `docs/UPSTREAM.md`.
