# Invariants

What must stay true about this product, one row per claim, each bound to the holder that refuses a violation and graded by what its green is worth. The rulebook's section on the invariants ledger defines the columns and the five rungs; the docs audit holds that every holder is in the tree and prints every claim held by review alone on every run, and whether a claim is true stays with review.

| Claim | Held by | Rung |
| --- | --- | --- |
| A word spelled in the other variety in living prose is named on every run where codespell is installed. | `scripts/audit_inquiry.py` "en-GB_to_en-US" | advised |
| No tracked text file carries an invisible character, a generated file apart. | `scripts/audit_inquiry.py` "check_invisible" | impossible |
| No tracked text file holds a byte outside UTF-8, a generated file apart. | `scripts/audit_inquiry.py` "check_encoding" | impossible |
| A marker that defers work, or a model's leftover, in living prose is named on every run. | `scripts/audit_inquiry.py` "VOCABULARY" | advised |
| Every evidence pin in a claim names a commit in this history. | `scripts/audit_inquiry.py` "check_pins" | impossible |
| Evidence that moved past its pin or its last verification is named on every run. | `scripts/audit_inquiry.py` "evidence paths moved past" | advised |
| Every manifest names a style the stale-pin scan has paths for. | `scripts/audit_inquiry.py` "check_manifest_style" | impossible |
| Two claims quoting one figure at one pin quote one value. | `scripts/audit_inquiry.py` "check_figures" | impossible |
| Every claim still standing is linked from a question, and every question links a claim or says it has none. | `scripts/audit_inquiry.py` "check_questions" | impossible |
| Every cited key in inquiry prose resolves in the bibliography and every bibliography entry closes with source standing. | `scripts/audit_inquiry.py` "check_bibliography" | impossible |
| A key outside the form is named where it stands, a bullet of the bibliography that is no entry and bracketed text shaped like a key, in a living document always and in a record from the rule's arrival. | `scripts/audit_inquiry.py` "check_key_form" | impossible |
| A Supported claim resting on a work below the declared evidence floor is named on every run. | `scripts/audit_inquiry.py` "advise_standing" | advised |
| A Supported claim resting on a work whose entry says retracted is named on every run, floor or none. | `scripts/audit_inquiry.py` "retracted since it was entered" | advised |
| Immutable claim, decision, and review records change only on their Status line or at a resolving link target. | `scripts/audit_inquiry.py` "check_record_immutability" | impossible |
| Every hosted arrow has a valid manifest serving real questions and named in a root CI workflow. | `scripts/audit_inquiry.py` "check_arrows" | impossible |
| An arrow's suite never checks a claim, and the audit never reaches into an arrow. | review | review |
| An upstream entry carries no address, URL, email, or absolute path. | `scripts/audit_inquiry.py` "check_upstream_entry" | impossible |
| An aligned project keeps a record that names its commit, the files its style carries verbatim as the alignment left them, and its alignment within the horizon or postponed in writing by an entry that names the aligned commit. | `scripts/audit_inquiry.py` "check_alignment" | impossible |
| A project whose last commit carries its style's records carries its upstream file. | `scripts/audit_inquiry.py` "check_upstream_kept" | impossible |
| An edition below the snapshot holds no path the workshop withholds, and its silent version names nothing of the style. | `scripts/cut_edition.py` "prove_silent" | listed cases |
| A file stripped for an edition differs from its source in comments and docstrings alone. | `scripts/cut_edition.py` "prove_strips" | listed cases |
