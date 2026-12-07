import argparse
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from rehitch.domain.exceptions import RehitchError, SessionNotFoundError
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.facade.cli.parser import parse_args
from rehitch.facade.cli.picker import select_transfer_interactively
from rehitch.facade.cli.presenter import (
    format_inspect,
    format_providers,
    format_sessions,
    format_skill_init,
    format_transfer,
    to_json,
)
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder
from rehitch.facade.schemas import SessionSummaryReport

PickerFn = Callable[[Sequence[SessionSummaryReport], str | None], tuple[SessionSummaryReport, HarnessId] | None]
LauncherFn = Callable[[str], int]


def _default_launcher(command: str) -> int:
    tokens = shlex.split(command)
    if not tokens:
        return 1
    proc = subprocess.run(  # noqa: S603  # executes user-requested harness binary from verified resume_command without shell
        tokens,
        encoding="utf-8",
        errors="replace",
        shell=False,
        check=False,
    )
    return int(proc.returncode)


def _handle_interactive(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    picker: PickerFn | None,
    launcher: LauncherFn | None,
    is_tty: bool | None,
) -> int:
    tty_ok = sys.stdin.isatty() if is_tty is None else is_tty
    if not tty_ok and picker is None:
        print("Interactive session selection requires a TTY; pass subcommands such as `rehitch list` or `rehitch transfer`.", file=sys.stderr)
        return 2
    sessions = active_engine.list_sessions(include_subagents=False)
    if not sessions:
        raise SessionNotFoundError("No discoverable local sessions exist.")
    choose = picker or select_transfer_interactively
    selected = choose(sessions, str(Path.cwd()))
    if selected is None:
        return 2
    source_summary, target_harness = selected
    report = active_engine.transfer(
        source_spec=source_summary.source_path,
        target_harness=target_harness,
        source_harness=source_summary.harness,
    )
    print(format_transfer(report))
    if args.launch:
        return (launcher or _default_launcher)(report.resume_command)
    return 0


def _handle_transfer(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    launcher: LauncherFn | None,
) -> int:
    source_spec = "--latest" if args.latest else args.target
    if not source_spec:
        print("Provide a session <target> or pass --latest to `rehitch transfer`.", file=sys.stderr)
        return 2
    report = active_engine.transfer(
        source_spec=source_spec,
        target_harness=args.target_harness,
        source_harness=args.source_harness,
        cwd_override=args.cwd_override,
        dry_run=bool(args.dry_run),
        exclude_current_turn=bool(args.exclude_current_turn),
        sync_memories=bool(args.sync_memories),
        max_tokens=args.max_tokens,
        output_bundle_path=args.output_bundle,
        allow_untested_cli=bool(args.allow_untested_cli),
    )
    print(to_json(report) if args.json else format_transfer(report))
    if args.launch and not report.dry_run:
        return (launcher or _default_launcher)(report.resume_command)
    return 0


def _handle_catalog(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    if args.catalog_command == "refresh":
        counts = active_engine.refresh_catalog(cwd_filter=args.cwd)
        if args.json:
            print(to_json({str(k): v for k, v in counts.items()}))
        else:
            print("\n".join(f"{k:12s} {v}" for k, v in counts.items()))
        return 0
    query = " ".join(args.query).strip() or None
    rows = active_engine.search_catalog(
        query=query,
        harness=args.harness,
        cwd=args.cwd,
        include_paths=bool(args.include_paths),
        limit=args.limit,
    )
    print(to_json(rows) if args.json else format_sessions(rows))
    return 0


def _dispatch_command(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    picker: PickerFn | None,
    launcher: LauncherFn | None,
    is_tty: bool | None,
) -> int:
    cmd = args.command
    if cmd is None:
        return _handle_interactive(args, active_engine, picker, launcher, is_tty)
    if cmd == "providers":
        statuses = active_engine.providers()
        print(to_json(statuses) if args.json else format_providers(statuses))
        return 0
    if cmd == "list":
        rows = active_engine.list_sessions(
            harness=args.harness,
            cwd=args.cwd,
            limit=args.limit,
            include_subagents=bool(args.include_subagents),
        )
        print(to_json(rows) if args.json else format_sessions(rows))
        return 0
    if cmd == "inspect":
        inspected = active_engine.inspect(
            args.target,
            harness=args.harness,
            verbose=bool(args.verbose),
        )
        print(to_json(inspected) if args.json else format_inspect(inspected))
        return 0
    if cmd == "transfer":
        return _handle_transfer(args, active_engine, launcher)
    if cmd == "catalog":
        return _handle_catalog(args, active_engine)
    if cmd == "init":
        init_report = active_engine.init_skills(
            uninstall=bool(args.uninstall),
            dry_run=bool(args.dry_run),
        )
        print(to_json(init_report) if args.json else format_skill_init(init_report))
        return 0
    return 2


def main(
    argv: Sequence[str] | None = None,
    *,
    engine: RehitchEngine | None = None,
    picker: PickerFn | None = None,
    launcher: LauncherFn | None = None,
    is_tty: bool | None = None,
) -> int:

    """

    Run the `rehitch` command-line interface and translate domain outcomes into exit codes.


    Parameters
    ----------
    argv : Sequence[str] | None
        Explicit argument list; reads `sys.argv[1:]` when omitted.
    engine : RehitchEngine | None
        Optional pre-built engine instance injected in tests without patching globals.
    picker : PickerFn | None
        Optional interactive session/harness selection callback for seam testing.
    launcher : LauncherFn | None
        Optional subprocess launch callback executed when `--launch` is requested.
    is_tty : bool | None
        Optional TTY flag overriding `sys.stdin.isatty()`.


    Returns
    -------
    exit_code : int
        Exit code (`0` success, `1` domain error, `2` CLI/TTY error, `3` target conflict, `4` verification failure).


    Raises
    ------
    None.

    """

    try:
        args = parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    active_engine = engine if engine is not None else RehitchEngineBuilder().build()
    try:
        return _dispatch_command(args, active_engine, picker, launcher, is_tty)
    except RehitchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
