# Invariants

What must stay true about this product, one row per claim, each bound to the holder that refuses a violation and graded by what its green is worth. The rulebook's section on the invariants ledger defines the columns and the five rungs; the docs audit holds that every holder is in the tree and prints every claim held by review alone on every run, and whether a claim is true stays with review.

| Claim | Held by | Rung |
| --- | --- | --- |
| A word spelled in the other variety in living prose is named on every run where codespell is installed. | `scripts/audit_docs.py` "en-GB_to_en-US" | advised |
| No tracked text file carries an invisible character, a generated file apart. | `scripts/audit_docs.py` "check_invisible" | impossible |
| No tracked text file holds a byte outside UTF-8, a generated file apart. | `scripts/audit_docs.py` "check_encoding" | impossible |
| No comment in the tree defers work with a marker. | `pyproject.toml` "FIX" | impossible |
| The domain and the services never import the facade, an adapter, questionary, sqlite3, or subprocess. | `pyproject.toml` "The core stays inside the ports" | impossible |
| Dependencies point one way, from the facade through the services to the domain, never back. | `pyproject.toml` "The Dependency Rule points one way" | impossible |
| No module in the package imports a Unix-only standard-library module. | `tests/src/rehitch/test_package.py` "test_no_module_imports_a_unix_only_stdlib_module" | listed cases |
| No suite replaces a collaborator by patching a module's internals. | `scripts/audit_docs.py` "module mocking is banned" | impossible |
| Every `<rehitch-origin>` and `<rehitch-event>` block unwraps back to its exact domain event across multi-hop conversions without nested wrapping. | `tests/src/rehitch/services/formatting/test_provenance_formatter.py` "test_property_rehitch_blocks_round_trip_without_nesting" | generated cases |
| A transfer outcome crosses the facade boundary without losing or inventing counts or warnings. | `tests/src/rehitch/facade/translators/test_domain_to_facade.py` "test_property_transfer_outcome_crosses_facade_without_loss" | generated cases |
| Every unfinished trailing tool call or dangling user prompt is trimmed to a settled turn boundary with an explicit interrupted-turn marker. | `tests/src/rehitch/services/normalization/test_turn_boundary.py` "test_property_normalized_timeline_ends_on_settled_turn" | generated cases |
| A failed post-write verification rolls back every created file and restores every modified backup byte for byte. | `tests/src/rehitch/services/transfer/test_transfer_service.py` "test_failed_verification_rolls_back_all_target_writes" | listed cases |
| Private or cryptographic reasoning signatures never enter a written target session on any of the sixteen routes. | `tests/src/rehitch/services/transfer/test_transfer_service.py` "test_all_sixteen_routes_strip_cryptographic_signatures" | listed cases |
| A broken plugin candidate found during discovery is logged and skipped, never fatal. | `tests/src/rehitch/adapters/registry/test_harness_registry.py` "test_broken_plugin_candidate_is_logged_and_skipped_without_failing" | listed cases |
| Invalid port injections into the fluent builder fail immediately with TypeError at wiring time. | `tests/src/rehitch/facade/engine/test_engine.py` "test_builder_rejects_invalid_port_injections_at_wiring_time" | listed cases |
| An upstream entry carries no address, URL, email, or absolute path. | `scripts/audit_docs.py` "check_upstream_entry" | impossible |
| An aligned project keeps a record that names its commit, the files its style carries verbatim as the alignment left them, and its alignment within the horizon or postponed in writing by an entry that names the aligned commit. | `scripts/audit_docs.py` "check_alignment" | impossible |
| A project whose last commit carries its style's records carries its upstream file. | `scripts/audit_docs.py` "check_upstream_kept" | impossible |
| An edition below the snapshot holds no path the workshop withholds, and its silent version names nothing of the style. | `scripts/cut_edition.py` "prove_silent" | listed cases |
| A file stripped for an edition differs from its source in comments and docstrings alone. | `scripts/cut_edition.py` "prove_strips" | listed cases |
| A multi-compacted session whose active post-compaction slice fits a compaction-aware target transfers natively with no overflow archive. | `tests/src/rehitch/services/normalization/test_window_fitter.py` "test_native_compaction_replay_passes_through_without_archive" | listed cases |
| An oversized single-turn tool output is archived verbatim and bounded within the target token budget before native emission. | `tests/src/rehitch/services/normalization/test_window_fitter.py` "test_giant_single_turn_tool_output_is_archived_and_bounded" | listed cases |
| OpenCode SQLite session reads bound payload bytes per fetched session rather than rejecting large shared multi-session databases. | `tests/src/rehitch/adapters/harnesses/opencode/test_opencode_adapter.py` "test_opencode_shared_db_bounds_per_session_not_whole_database" | listed cases |
| Default Antigravity transfers stay within a 160k token window safe across 200k and 1M models unless overridden. | `tests/src/rehitch/services/transfer/test_transfer_service.py` "test_antigravity_default_budget_stays_safe_for_200k_models_unless_overridden" | listed cases |
| Internal provenance metadata never alters an event's offline token estimate. | `tests/src/rehitch/services/normalization/test_token_estimator.py` "test_property_provenance_metadata_never_changes_event_token_estimate" | generated cases |
| Inline PNG, JPEG, GIF, and WebP attachments estimate vision tokens from image header dimensions rather than base64 payload length. | `tests/src/rehitch/services/normalization/test_token_estimator.py` "test_image_attachments_estimate_tokens_from_raster_headers_without_base64_inflation" | listed cases |
| Antigravity summary updates execute via WAL-safe in-place SQLite transactions with row-level rollback and emit agy 1.5.31 raw_summary protobuf metadata. | `tests/src/rehitch/adapters/harnesses/antigravity/test_antigravity_adapter.py` "test_antigravity_1_5_31_raw_summary_and_concurrent_wal_write" | listed cases |
| Inline attachments transferred through Antigravity materialize under session-scoped brain attachments, round-trip back to image-capable harnesses, and refuse path traversal. | `tests/src/rehitch/adapters/harnesses/antigravity/test_antigravity_adapter.py` "test_antigravity_brain_attachments_round_trip_and_refuse_traversal" | listed cases |
