# Invariants

| Claim | Held by | Rung |
|---|---|---|
| A word spelled in the other English variety in living prose is named whenever codespell runs. | `scripts/audit_inquiry.py` "en-GB_to_en-US" | advised |
| No tracked text file carries an invisible Unicode control or zero-width character. | `scripts/audit_inquiry.py` "check_invisible" | impossible |
| Every cited key in inquiry prose resolves in the bibliography and ends with source standing. | `scripts/audit_inquiry.py` "check_bibliography" | impossible |
| No unbackticked bracketed expression outside markdown links or valid citation keys stays in prose. | `scripts/audit_inquiry.py` "check_citations" | impossible |
| Living documents stay within word budgets and tracked inquiry files obey the em-dash limit. | `scripts/audit_inquiry.py` "check_em_dashes" | impossible |
| Immutable claim, decision, and review records suffer no post-commit content edits. | `scripts/audit_inquiry.py` "check_record_immutability" | impossible |
| Every hosted arrow has a valid manifest serving real questions and named in CI workflows. | `scripts/audit_inquiry.py` "check_arrows" | impossible |
| Upstream alignment entries omit addresses, URLs, emails, and absolute filesystem paths. | `scripts/audit_inquiry.py` "check_upstream_entry" | impossible |
| No inquiry prose rests on undocumented live-server probing; only static local fixture specs are cited until experimental code is verified on main. | review | review |
