import argparse
import re
from collections.abc import Sequence

from rehitch.core.config import FILE_KINDS
from rehitch.core.version import VERSION
from rehitch.domain.schemas.provenance import HARNESS_IDS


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


def _parse_file_kinds(raw: str) -> tuple[str, ...]:
    if raw.strip().lower() in {"none", "all"}:
        return () if raw.strip().lower() == "none" else FILE_KINDS
    kinds = tuple(part.strip().lower() for part in raw.split(",") if part.strip())
    unknown = [kind for kind in kinds if kind not in FILE_KINDS]
    if unknown or not kinds:
        raise argparse.ArgumentTypeError(f"choose from {', '.join(FILE_KINDS)}, all, or none, separated by commas")
    return kinds


def _parse_turns(raw: str) -> tuple[int, int | None]:
    match = re.fullmatch(r"\s*(\d{0,9})\s*(-?)\s*(\d{0,9})\s*", raw)
    if match is None or not (match.group(1) or match.group(3)):
        raise argparse.ArgumentTypeError("name turns as 10-20, 10- (to the end), -20 (from the start), or 12")
    first = int(match.group(1) or 1)
    last = first if not match.group(2) else int(match.group(3)) if match.group(3) else None
    if first < 1 or last == 0:
        raise argparse.ArgumentTypeError("turns are counted from 1")
    return (first, last) if last is None or first <= last else (last, first)


def _add_turns_arg(target_parser: argparse.ArgumentParser, note: str) -> None:
    target_parser.add_argument(
        "--turns",
        type=_parse_turns,
        metavar="RANGE",
        help=f"Keep only these turns, such as 10-20, 10-, or -20{note}.",
    )


def _add_files_arg(target_parser: argparse.ArgumentParser, note: str) -> None:
    target_parser.add_argument(
        "--files",
        type=_parse_file_kinds,
        metavar="KINDS",
        help=f"Attached files to carry: images,text,documents,other, or all, or none{note}.",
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
    _add_turns_arg(p_xfer, "")
    p_xfer.add_argument(
        "--replace",
        action="store_true",
        help="Back up and remove the copy an earlier transfer of this session made, if it was not touched since.",
    )
    _add_files_arg(p_xfer, " (default: the `files` setting)")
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


def _register_export_subparser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_exp = sub.add_parser("export", help="Package a local session into a portable cross-machine .rehitch archive.")
    p_exp.add_argument("target", nargs="?", help="Source session ID, prefix, or path on disk.")
    p_exp.add_argument("--latest", action="store_true", help="Export the most recently updated session.")
    p_exp.add_argument("--from", dest="source_harness", choices=HARNESS_IDS, help="Explicit source harness.")
    p_exp.add_argument("--cwd", help="Restrict --latest lookup to one workspace directory.")
    p_exp.add_argument(
        "-o",
        "--output",
        dest="output_path",
        help="Destination .rehitch file path or directory (defaults to current directory).",
    )
    p_exp.add_argument(
        "--canonical-only",
        action="store_true",
        help="Omit raw native vendor files and cryptographic signatures; export canonical timeline only.",
    )
    p_exp.add_argument(
        "--no-memories",
        action="store_true",
        help="Exclude workspace memory files and memory snapshots from the exported archive.",
    )
    p_exp.add_argument("--exclude-current-turn", action="store_true", help="Trim an active trailing turn before export.")
    p_exp.add_argument("--overwrite", action="store_true", help="Replace an existing output archive with rollback backup.")
    _add_turns_arg(p_exp, "; leaves the raw native files out")
    p_exp.add_argument(
        "--redact",
        action="store_true",
        help="Replace the secrets that are found by labels; leaves the raw native files out.",
    )
    p_exp.add_argument(
        "--format",
        dest="export_format",
        choices=("rehitch", "markdown", "atif"),
        default="rehitch",
        help="Write a .rehitch bundle, a Markdown transcript that anybody can read, or an ATIF 2.0 trajectory for "
        "evaluation and training tools. Only a bundle can be imported again.",
    )
    p_exp.add_argument(
        "--short",
        action="store_true",
        help="Write one line for each tool call of a transcript; needs --format markdown.",
    )
    p_exp.add_argument("--dry-run", action="store_true", help="Validate and compute bundle metadata without writing.")
    _add_source_limit_args(p_exp)
    p_exp.add_argument("--json", action="store_true", help="Emit structured JSON output.")


def _register_import_subparser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_imp = sub.add_parser("import", help="Verify and install a portable .rehitch archive into a local harness store.")
    p_imp.add_argument("bundle", help="Path to an existing .rehitch archive file.")
    p_imp.add_argument(
        "--to",
        dest="target_harness",
        choices=HARNESS_IDS,
        help="Destination harness (defaults to the bundle's original source harness).",
    )
    p_imp.add_argument("--cwd", dest="cwd_override", help="Bind the imported session to this local workspace directory.")
    p_imp.add_argument(
        "--create-cwd",
        action="store_true",
        help="Create the directory named by --cwd if it does not already exist on this machine.",
    )
    p_imp.add_argument(
        "--mode",
        choices=("auto", "native", "canonical"),
        default="auto",
        help="Restore mode: auto (native when same harness, canonical otherwise), native, or canonical.",
    )
    p_imp.add_argument(
        "--preserve-id",
        dest="preserve_session_id",
        action="store_true",
        help="Keep the original session ID; needs a bare native restore and an ID in the harness's own form that its store does not hold yet.",
    )
    p_imp.add_argument("--sync-memories", action="store_true", help="Write bundled memories into target native memory files.")
    p_imp.add_argument("--max-tokens", type=int, help="Override target token budget (forces canonical pipeline).")
    p_imp.add_argument("--output-bundle", help="Custom output bundle file path (for OpenCode standalone bundles).")
    p_imp.add_argument("--allow-untested-cli", action="store_true", help="Allow writing when target CLI version is untested.")
    _add_files_arg(p_imp, " (forces canonical pipeline)")
    reasoning_group = p_imp.add_mutually_exclusive_group()
    reasoning_group.add_argument(
        "--include-reasoning",
        dest="include_reasoning",
        action="store_true",
        default=None,
        help="Inline reasoning summaries even when targeting Claude (forces canonical pipeline).",
    )
    reasoning_group.add_argument(
        "--omit-reasoning",
        dest="include_reasoning",
        action="store_false",
        help="Omit reasoning summaries for any target harness (forces canonical pipeline).",
    )
    p_imp.add_argument("--inspect", action="store_true", help="Inspect bundle manifest metadata without importing.")
    p_imp.add_argument("--dry-run", action="store_true", help="Validate workspace and counts without writing target stores.")
    p_imp.add_argument(
        "--launch",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Launch the returned resume command after import completes.",
    )
    _add_source_limit_args(p_imp)
    p_imp.add_argument("--json", action="store_true", help="Emit structured JSON output.")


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
        description="Convert local coding-assistant sessions across harnesses and machines with chronological provenance.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"rehitch {VERSION}",
    )
    parser.add_argument(
        "--launch",
        action="store_true",
        default=False,
        help="Launch the target harness CLI using the emitted resume command after selection, transfer, or import.",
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

    p_inspect = sub.add_parser("inspect", help="Inspect structural counts of one session or .rehitch bundle.")
    p_inspect.add_argument("target", nargs="?", help="Session ID, unique prefix, file path, or .rehitch archive.")
    p_inspect.add_argument("--latest", action="store_true", help="Inspect the most recently updated session.")
    p_inspect.add_argument("--harness", choices=HARNESS_IDS, help="Restrict lookup to one harness.")
    p_inspect.add_argument("--cwd", help="Restrict --latest lookup to one workspace directory.")
    p_inspect.add_argument("--turns", action="store_true", help="List every turn with its number and the start of its prompt.")
    p_inspect.add_argument("--verbose", action="store_true", help="Include short per-event previews.")
    _add_source_limit_args(p_inspect)
    p_inspect.add_argument("--json", action="store_true", help="Emit structured JSON output.")

    _register_transfer_subparser(sub)
    _register_export_subparser(sub)
    _register_import_subparser(sub)
    _register_catalog_subparser(sub)

    p_clean = sub.add_parser("clean", help="List Rehitch's old backups and unused overflow archives, or delete them.")
    p_clean.add_argument("--yes", action="store_true", help="Delete what is listed.")
    p_clean.add_argument("--json", action="store_true", help="Emit structured JSON output.")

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
