import argparse
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version

from rehitch.domain.schemas.provenance import HARNESS_IDS


def _package_version() -> str:
    try:
        return version("rehitch")
    except PackageNotFoundError:
        return "0.0.1"


def _add_source_limit_args(target_parser: argparse.ArgumentParser, *, is_root: bool = False) -> None:
    default_val: object = None if is_root else argparse.SUPPRESS
    target_parser.add_argument(
        "--max-source-bytes",
        type=int,
        default=default_val,
        help="Override maximum source session payload byte limit.",
    )
    target_parser.add_argument(
        "--max-records",
        type=int,
        default=default_val,
        help="Override maximum parsed record limit per source transcript.",
    )


def _register_transfer_subparser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_xfer = sub.add_parser("transfer", help="Convert one session cleanly into a target harness store.")
    p_xfer.add_argument("target", nargs="?", help="Source session ID, prefix, or path on disk.")
    p_xfer.add_argument("--latest", action="store_true", help="Convert the most recently updated session.")
    p_xfer.add_argument("--to", dest="target_harness", choices=HARNESS_IDS, required=True, help="Destination harness.")
    p_xfer.add_argument("--from", dest="source_harness", choices=HARNESS_IDS, help="Explicit source harness.")
    p_xfer.add_argument("--cwd", dest="cwd_override", help="Override target workspace working directory.")
    p_xfer.add_argument("--dry-run", action="store_true", help="Validate and compute counts without modifying target stores.")
    p_xfer.add_argument("--exclude-current-turn", action="store_true", help="Trim the active /rehitch prompt turn at the tail.")
    p_xfer.add_argument("--sync-memories", action="store_true", help="Write portable memories into target native memory files.")
    p_xfer.add_argument("--max-tokens", type=int, help="Override the target default token budget.")
    _add_source_limit_args(p_xfer)
    p_xfer.add_argument("--output-bundle", help="Custom output bundle file path (for OpenCode standalone bundles).")
    p_xfer.add_argument("--allow-untested-cli", action="store_true", help="Allow writing when target CLI version is untested.")
    reasoning_group = p_xfer.add_mutually_exclusive_group()
    reasoning_group.add_argument(
        "--include-reasoning",
        dest="include_reasoning",
        action="store_true",
        default=None,
        help="Inline reasoning summaries even when targeting Claude.",
    )
    reasoning_group.add_argument(
        "--omit-reasoning",
        dest="include_reasoning",
        action="store_false",
        help="Omit reasoning summaries for any target harness (already the default for Claude).",
    )
    p_xfer.add_argument(
        "--launch",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Launch the returned resume command on completion.",
    )
    p_xfer.add_argument("--json", action="store_true", help="Emit structured JSON output.")


def _register_catalog_subparser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_cat = sub.add_parser("catalog", help="Index and query lightweight local session metadata.")
    cat_sub = p_cat.add_subparsers(dest="catalog_command", required=True)
    p_cat_ref = cat_sub.add_parser("refresh", help="Incrementally refresh catalog metadata from all harness roots.")
    p_cat_ref.add_argument("--cwd", help="Restrict discovery refresh to one workspace directory.")
    _add_source_limit_args(p_cat_ref)
    p_cat_ref.add_argument("--json", action="store_true", help="Emit structured JSON output.")

    p_cat_search = cat_sub.add_parser("search", help="Search indexed session titles, IDs, and optionally paths.")
    p_cat_search.add_argument("query", nargs="*", help="Space-separated case-insensitive tokens to match.")
    p_cat_search.add_argument("--harness", choices=HARNESS_IDS, help="Restrict results to one harness.")
    p_cat_search.add_argument("--cwd", help="Restrict results to a workspace directory.")
    p_cat_search.add_argument("--include-paths", action="store_true", help="Also search CWD and source file paths.")
    p_cat_search.add_argument("--limit", type=int, default=25, help="Maximum matching rows returned.")
    p_cat_search.add_argument("--json", action="store_true", help="Emit structured JSON output.")


def build_parser() -> argparse.ArgumentParser:

    """

    Construct the command-line argument parser for the `rehitch` CLI.


    Parameters
    ----------
    None.


    Returns
    -------
    argparse.ArgumentParser
        Configured root parser and subcommand definitions.


    Raises
    ------
    None.

    """

    parser = argparse.ArgumentParser(
        prog="rehitch",
        description="Convert local coding-assistant sessions across harnesses with chronological provenance.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"rehitch {_package_version()}",
    )
    parser.add_argument(
        "--launch",
        action="store_true",
        default=False,
        help="Launch the target harness CLI using the emitted resume command after selection or transfer.",
    )
    _add_source_limit_args(parser, is_root=True)
    sub = parser.add_subparsers(dest="command")

    p_prov = sub.add_parser("providers", help="Show installed harnesses, versions, and resolved OS store paths.")
    p_prov.add_argument("--json", action="store_true", help="Emit structured JSON output.")

    p_list = sub.add_parser("list", help="List discoverable local coding sessions.")
    p_list.add_argument("--harness", choices=HARNESS_IDS, help="Restrict listing to one harness.")
    p_list.add_argument("--cwd", help="Filter sessions matching this workspace directory.")
    p_list.add_argument("--limit", type=int, default=25, help="Maximum sessions displayed.")
    p_list.add_argument("--include-subagents", action="store_true", help="Include subagent child sessions.")
    _add_source_limit_args(p_list)
    p_list.add_argument("--json", action="store_true", help="Emit structured JSON output.")

    p_inspect = sub.add_parser("inspect", help="Inspect structural counts and boundary state of one session.")
    p_inspect.add_argument("target", nargs="?", help="Session ID, unique prefix, or file path.")
    p_inspect.add_argument("--latest", action="store_true", help="Inspect the most recently updated session.")
    p_inspect.add_argument("--harness", choices=HARNESS_IDS, help="Restrict lookup to one harness.")
    p_inspect.add_argument("--cwd", help="Restrict --latest lookup to one workspace directory.")
    p_inspect.add_argument("--verbose", action="store_true", help="Include short per-event previews.")
    _add_source_limit_args(p_inspect)
    p_inspect.add_argument("--json", action="store_true", help="Emit structured JSON output.")

    _register_transfer_subparser(sub)
    _register_catalog_subparser(sub)

    p_init = sub.add_parser("init", help="Install or remove managed /rehitch SKILL.md helpers.")
    p_init.add_argument("--uninstall", action="store_true", help="Remove only rehitch-managed skill files.")
    p_init.add_argument("--dry-run", action="store_true", help="Preview skill installations or removals.")
    p_init.add_argument("--json", action="store_true", help="Emit structured JSON output.")

    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:

    """

    Parse CLI arguments for the `rehitch` executable.


    Parameters
    ----------
    argv : Sequence[str] | None
        Explicit argument list; reads `sys.argv[1:]` when omitted.


    Returns
    -------
    argparse.Namespace
        Parsed argument namespace ready for CLI dispatch.


    Raises
    ------
    None.

    """

    return build_parser().parse_args(list(argv) if argv is not None else None)
