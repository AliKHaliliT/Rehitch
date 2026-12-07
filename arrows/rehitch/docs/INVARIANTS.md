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
| An upstream entry carries no address, URL, email, or absolute path. | `scripts/audit_docs.py` "check_upstream_entry" | impossible |
| Architecture and invariants prose reflect verified on-disk modules rather than planned symbols. | review | review |
