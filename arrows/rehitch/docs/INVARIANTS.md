# Invariants

| Claim | Held by | Rung |
|---|---|---|
| A word spelled in the other variety in living prose is named on every run where codespell is installed. | `scripts/audit_docs.py` "en-GB_to_en-US" | advised |
| No tracked text file carries an invisible character, a generated file apart. | `scripts/audit_docs.py` "check_invisible" | impossible |
| No comment in the tree defers work with a marker. | `pyproject.toml` "FIX" | impossible |
| The domain and the services never import the facade, an adapter, questionary, sqlite3, or subprocess. | `pyproject.toml` "The core stays inside the ports" | impossible |
| No module in the package imports a Unix-only standard-library module. | `tests/src/rehitch/test_package.py` "test_no_module_imports_a_unix_only_stdlib_module" | listed cases |
| No suite replaces a collaborator by patching a module's internals. | `scripts/audit_docs.py` "module mocking is banned" | impossible |
| Every `<rehitch-origin>` and `<rehitch-event>` block unwraps back to its exact domain event across multi-hop conversions without nested wrapping. | `tests/src/rehitch/services/formatting/test_provenance_formatter.py` "test_property_rehitch_blocks_round_trip_without_nesting" | generated cases |
| A transfer outcome crosses the facade boundary without losing or inventing counts or warnings. | `tests/src/rehitch/facade/translators/test_domain_to_facade.py` "test_property_transfer_outcome_crosses_facade_without_loss" | generated cases |
| Every unfinished trailing tool call or dangling user prompt is trimmed to a settled turn boundary with an explicit interrupted-turn marker. | `tests/src/rehitch/services/normalization/test_turn_boundary.py` "test_property_normalized_timeline_ends_on_settled_turn" | generated cases |
| A failed post-write verification rolls back every created file and restores every modified backup byte for byte. | `tests/src/rehitch/services/transfer/test_transfer_service.py` "test_failed_verification_rolls_back_all_target_writes" | listed cases |
| Private or cryptographic reasoning signatures never enter a written target session on any of the sixteen routes. | `tests/src/rehitch/services/transfer/test_transfer_service.py` "test_all_sixteen_routes_strip_cryptographic_signatures" | listed cases |
| An upstream entry carries no address, URL, email, or absolute path. | `scripts/audit_docs.py` "check_upstream_entry" | impossible |
| Architecture and invariants prose reflect verified on-disk modules rather than planned symbols. | review | review |
