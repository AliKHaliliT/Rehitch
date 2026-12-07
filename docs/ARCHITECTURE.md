# Architecture

This inquiry joins an empirical question and claim ledger at the root with a standalone Python package arrow inside `arrows/`.

## Layout

```text
rehitch-inquiry/
├── .codespellignore        # Domain and author spellings outside standard dictionaries
├── .editorconfig           # Line endings and indentation shared across editors
├── .gitattributes          # End-of-line policy and generated fixture exclusions
├── .gitignore              # Ignored virtual environments, caches, and worktrees
├── .github/
│   └── workflows/
│       └── ci.yml          # Pinned CI workflow running inquiry and rehitch gates
├── AGENTS.md               # Entry point and complete documentation index
├── README.md               # Inquiry overview, prerequisites, and commands
├── STATE.md                # Living state register
├── docs/
│   ├── ADOPTION.md         # Frozen template adoption law
│   ├── ARCHITECTURE.md     # This room map
│   ├── BASELINE.md         # Required baseline inventory and triggers
│   ├── BIBLIOGRAPHY.md     # Primary manuals, specifications, and cited literature
│   ├── CONDUCT.md          # Frozen engineering conduct rules
│   ├── CONVENTIONS.md      # Frozen document species rules
│   ├── EDITIONS.md         # Frozen public edition cutting rules
│   ├── FOLD.md             # Frozen claim synthesis procedure
│   ├── GATE.md             # Frozen CI verification rules
│   ├── INVARIANTS.md       # Inquiry-layer mechanical and review ledger
│   ├── LANDING.md          # Frozen branch landing rules
│   ├── LIVING.md           # Frozen living document constraints
│   ├── METHOD.md           # Search and screening procedure bound to this field
│   ├── PASSES.md           # Frozen pass execution rules
│   ├── PROSE.md            # Frozen prose style rules
│   ├── QUESTIONS.md        # Inquiry aim and four numbered questions
│   ├── RECORDS.md          # Frozen record immutability rules
│   ├── REPORTING.md        # Frozen audit reporting rules
│   ├── REVIEWS.md          # Frozen review record and log schema
│   ├── RULES.md            # Frozen evidence and testing law
│   ├── SOURCES.md          # Frozen bibliography standing law
│   ├── UPSTREAM.md         # Upstream `Quiver` alignment pin and open items
│   ├── arrows/             # Manifests linking each workspace arrow to claims
│   ├── claims/             # Immutable conjecture and settled claim records
│   ├── decisions/          # Inquiry architectural decisions from 0001
│   └── inherited/          # Frozen `Quiver` decision records at alignment commit
├── edition/
│   ├── overlay/            # Files laid over a cut public edition
│   └── withheld.txt        # Paths withheld from public edition exports
├── scripts/
│   ├── audit_inquiry.py    # Self-auditing inquiry checker
│   └── cut_edition.py      # Reproducible public edition cutter
└── arrows/
    └── rehitch/            # Self-contained Keel-style package and CLI arrow
```

## Rooms and arrows

Only one arrow lives under `arrows/` today. The [rehitch manifest](arrows/rehitch.md) binds [arrows/rehitch](../arrows/rehitch/README.md) to questions 1 through 4 and records every claim commit pin once verified. The package itself owns its own Keel documentation, invariants, tests, and audit script inside its folder.
