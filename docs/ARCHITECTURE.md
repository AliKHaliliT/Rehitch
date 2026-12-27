# Architecture

The map of the inquiry as it is today. The inquiry layer holds no code beyond
the style's two tools, the audit and the edition tool; its structure is the
flow of knowledge.

## The flow

```text
docs/QUESTIONS.md ──asks──▶ questions ──decompose into──▶ conjectures (claims at Status: Conjecture)
        │                                                         │
        │ cites                                                   │ runs an experiment in
        ▼                                                         ▼
docs/BIBLIOGRAPHY.md                                     arrows/rehitch/   (Keel's law)
                                                                  │
                                                                  │ produces results, quoted and
                                                                  │ pinned to the host commit
                                                                  ▼
                                                 docs/claims/NNNN  (Conjecture, Supported, Refuted, Stale, Superseded)
                                                                  ▲
                                           docs/arrows/rehitch.md  lists what rests on the arrow
```

The aim stands over four numbered questions, and every claim still standing is
linked from a question it serves, which the audit holds, so the map and the
ledger cannot drift apart unseen. A conjecture is written before its
experiment. Evidence flips it to Supported or Refuted, quoting the results and
pinning the commit whose tree produced them. Movement of the arrow past a pin,
or past a claim's latest verification, raises the audit's advisory, and a
person answers it by re-verifying in the arrow's manifest when the figures
reproduce, superseding when they do not, or flipping to Stale.

## The arrows

One arrow today. [rehitch](arrows/rehitch.md) is a Keel-style installable
Python package and CLI arrow under `arrows/rehitch/` carrying the canonical
domain schemas, XML provenance codec, settled turn-boundary trimmer, offline
overflow window fitter, four bidirectional harness adapters (Claude Code,
OpenAI Codex, Google Antigravity, and OpenCode), SQLite session catalog,
`/rehitch` skill installer, and guarded facade SDK and CLI. Its layers obey
Keel's Dependency Rule, enforced by its own import-linter configuration.

## Rooms

```text
Rehitch/
├── .codespellignore        # Project domain terms outside standard dictionaries
├── .editorconfig           # Vendor-neutral line endings and indentation
├── .gitattributes          # End-of-line policy and generated fixture exclusions
├── .gitignore              # Ignored virtual environments, caches, and worktrees
├── .github/workflows/      # Pinned CI workflow running landing, inquiry, and rehitch gates, and the release workflow
├── AGENTS.md               # Entry point, commands, and single documentation index
├── LICENSE                 # MIT license for the repository
├── README.md               # Inquiry overview, philosophy, and setup guide
├── STATE.md                # Living state register (Now / Next / Deferred / Blocked)
├── docs/                   # Questions, bibliography, invariants, rulebook, records, arrow manifests
├── edition/                # Overlay files laid over cut hand-made editions
├── scripts/                # Inquiry audit and edition tool
└── arrows/rehitch/         # Self-contained Keel-style package and CLI arrow
```

## Testing

The inquiry layer is tested by `scripts/audit_inquiry.py`, whose own rules are
proven by `--selftest` against planted defects, and the edition tool,
`scripts/cut_edition.py`, proves itself the same way on a project of its own
making. Arrow code is tested by `arrows/rehitch`'s own suite under Keel's
testing contract; the inquiry audit never reaches into an arrow, and an arrow's
suite never checks a claim.

## Passes over the literature

Reading enters the same chain as running. When a literature pass runs over a
slice of a question, it follows `docs/METHOD.md` and `docs/FOLD.md`, records
its pass in the `reviews/` folder under `docs/`, and logs screening decisions
in the `screening/` folder under `docs/`; those folders join the tree with the
first pass that populates them.

## Exemplars

The map says where things live; these files say how they read. An artifact of a
kind listed here is cut from its exemplar and rewritten, never written fresh
from the rule, because the rule names what must exist and only these bytes
carry the dialect.

- A settled claim with its pin and figures: `docs/claims/0009-turn-graph-reconstruction-verified-across-four-harnesses.md`.
- A superseded conjecture: `docs/claims/0001-turn-graph-reconstruction-preserves-exact-order.md`.
- A decision record: `docs/decisions/0002-realign-to-quiver-at-f9f24a9-and-replace-broken-pins.md`.
- An arrow manifest: `docs/arrows/rehitch.md`.
- The aim and the questions, each with its decomposition: `docs/QUESTIONS.md`.
- The upstream alignment file: `docs/UPSTREAM.md`.
