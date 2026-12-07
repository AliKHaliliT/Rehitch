# Agent orientation

The `rehitch-inquiry` repository holds an empirical engineering inquiry into cross-harness coding session portability and an experimental [package arrow](arrows/rehitch/) that implements deterministic local conversions across Claude Code, OpenAI Codex, Google Antigravity, and OpenCode.

A session working at the inquiry level checks the inquiry gate before landing a branch on `main`: `python scripts/audit_inquiry.py`. A session editing `arrows/rehitch/` enters that arrow directory and checks its own Keel gate as well as the inquiry gate from the root.

## Documentation index

| Document | Species | Purpose |
|---|---|---|
| [README](README.md) | overview | Project entry point and workspace orientation |
| [STATE](STATE.md) | register | Living log of in-flight, queued, deferred, and blocked work |
| [ARCHITECTURE](docs/ARCHITECTURE.md) | map | Repository structure and room inventory |
| [QUESTIONS](docs/QUESTIONS.md) | map | Inquiry aim and four empirical format and fidelity questions |
| [BIBLIOGRAPHY](docs/BIBLIOGRAPHY.md) | register | Primary vendor manuals, specifications, and cited literature |
| [INVARIANTS](docs/INVARIANTS.md) | register | Claims held mechanically or by review over the inquiry layer |
| [UPSTREAM](docs/UPSTREAM.md) | register | Alignment pin against `Quiver` and open upstream entries |
| [BASELINE](docs/BASELINE.md) | rule | Required baseline files and addition triggers |
| [CONDUCT](docs/CONDUCT.md) | rule | Engineering discipline and verification rules |
| [CONVENTIONS](docs/CONVENTIONS.md) | rule | Document species rules and prose discipline |
| [ADOPTION](docs/ADOPTION.md) | rule | Template adoption and re-alignment rules |
| [EDITIONS](docs/EDITIONS.md) | rule | Public edition cutting rules |
| [FOLD](docs/FOLD.md) | rule | Verification and claim synthesis stage rules |
| [GATE](docs/GATE.md) | rule | CI workflow and check requirements |
| [LANDING](docs/LANDING.md) | rule | Branch landing and cleanup rules |
| [LIVING](docs/LIVING.md) | rule | Constraints on living documents and `STATE.md` |
| [METHOD](docs/METHOD.md) | rule | Literature and technical pass procedure with field bindings |
| [PASSES](docs/PASSES.md) | rule | Rules for executing a technical pass |
| [PROSE](docs/PROSE.md) | rule | Style, spelling, and formatting rules |
| [RECORDS](docs/RECORDS.md) | rule | Immutability rules for claim, decision, and review records |
| [REPORTING](docs/REPORTING.md) | rule | Status and audit reporting format |
| [REVIEWS](docs/REVIEWS.md) | rule | Structure rules for review records and screening logs |
| [RULES](docs/RULES.md) | rule | Core rulebook for evidence, tests, and claims |
| [SOURCES](docs/SOURCES.md) | rule | Source taxonomy and citation standing rules |
| [arrow: rehitch](docs/arrows/rehitch.md) | manifest | Claim-linked manifest for the `rehitch` Keel arrow |
| [claim 0001](docs/claims/0001-turn-graph-reconstruction-preserves-exact-order.md) | record | Conjecture covering Question 1 turn ordering |
| [claim 0002](docs/claims/0002-xml-provenance-envelopes-round-trip-across-hops.md) | record | Conjecture covering Question 2 multi-hop provenance |
| [claim 0003](docs/claims/0003-project-slug-and-uri-codecs-preserve-cwd-identity.md) | record | Conjecture covering Question 3 path normalization |
| [claim 0004](docs/claims/0004-boundary-trim-and-overflow-archival-pass-verification.md) | record | Conjecture covering Question 4 boundary trim and overflow archival |
| [0001. Adopt the Quiver style as this inquiry's law](docs/decisions/0001-adopt-the-quiver-style-as-this-inquiry-s-law.md) | record | Host adoption record for the `Quiver` template |
| [inherited decisions](docs/inherited/) | record | Frozen upstream `Quiver` decision records `0001` through `0142` |
