import argparse
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import AmbiguousSessionError, RehitchError, SessionNotFoundError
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
from rehitch.facade.schemas import SessionSummaryReport, TransferReport

PickerFn = Callable[[Sequence[SessionSummaryReport], str | None], tuple[SessionSummaryReport, HarnessId] | None]
LauncherFn = Callable[[str], int]


def _split_step_tokens(step: str) -> list[str]:
    is_windows = os.name == "nt"
    try:
        tokens = shlex.split(step, posix=not is_windows)
    except ValueError as exc:
        raise RehitchError(f"Malformed resume command `{step}`: {exc}") from exc
    if is_windows:
        return [
            tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {'"', "'"} else tok
            for tok in tokens
        ]
    return tokens


def _default_launcher(command: str, cwd: str | None = None) -> int:
    steps = [part.strip() for part in command.split(" && ") if part.strip()]
    if not steps:
        return 1
    work_dir = cwd if (cwd and Path(cwd).is_dir()) else None
    for step in steps:
        tokens = _split_step_tokens(step)
        if not tokens:
            return 1
        executable = shutil.which(tokens[0])
        if executable is None:
            raise RehitchError(f"Executable '{tokens[0]}' not found on PATH while launching `{step}`.")
        try:
            proc = subprocess.run(  # noqa: S603  # executes user-requested harness binary from verified resume_command without shell
                [executable, *tokens[1:]],
                cwd=work_dir,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
            )
        except OSError as exc:
            raise RehitchError(f"Failed to launch `{step}`: {exc}") from exc
        if proc.returncode != 0:
            return int(proc.returncode)
    return 0


def _run_launcher(launcher: LauncherFn | None, report: TransferReport) -> int:
    if launcher is not None:
        return launcher(report.resume_command)
    return _default_launcher(report.resume_command, cwd=report.effective_cwd)


def _handle_interactive(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    picker: PickerFn | None,
    launcher: LauncherFn | None,
    is_tty: bool | None,
) -> int:
    tty_ok = (sys.stdin.isatty() and sys.stdout.isatty()) if is_tty is None else is_tty
    if not tty_ok and picker is None:
        print(
            "Interactive session selection requires a TTY; pass subcommands such as `rehitch list` or `rehitch transfer`.",
            file=sys.stderr,
        )
        return 2
    current_cwd = str(Path.cwd())
    sessions = active_engine.list_sessions(
        include_subagents=False,
        limit=100,
        prioritize_cwd=current_cwd,
    )
    if not sessions:
        raise SessionNotFoundError("No discoverable local sessions exist.")
    choose = picker or select_transfer_interactively
    selected = choose(sessions, current_cwd)
    if selected is None:
        return 2
    source_summary, target_harness = selected
    report = active_engine.transfer(
        source_spec=source_summary.source_path,
        target_harness=target_harness,
        source_harness=source_summary.harness,
    )
    print(format_transfer(report))
    if bool(getattr(args, "launch", False)):
        return _run_launcher(launcher, report)
    return 0


def _handle_list(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    if args.limit <= 0:
        print("`--limit` must be a positive integer.", file=sys.stderr)
        return 2
    prioritize = str(Path.cwd()) if args.cwd is None else None
    rows = active_engine.list_sessions(
        harness=args.harness,
        cwd=args.cwd,
        limit=args.limit,
        include_subagents=bool(args.include_subagents),
        prioritize_cwd=prioritize,
    )
    print(to_json(rows) if args.json else format_sessions(rows))
    return 0


def _handle_inspect(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    if args.latest and args.target:
        print("Pass either a session <target> or --latest to `rehitch inspect`, not both.", file=sys.stderr)
        return 2
    target = "--latest" if args.latest else args.target
    if not target:
        print("Provide a session <target> or pass --latest to `rehitch inspect`.", file=sys.stderr)
        return 2
    inspected = active_engine.inspect(
        target,
        harness=args.harness,
        cwd=args.cwd,
        verbose=bool(args.verbose),
    )
    print(to_json(inspected) if args.json else format_inspect(inspected))
    return 0


def _handle_transfer(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    launcher: LauncherFn | None,
) -> int:
    if args.latest and args.target:
        print("Pass either a session <target> or --latest to `rehitch transfer`, not both.", file=sys.stderr)
        return 2
    source_spec = "--latest" if args.latest else args.target
    if not source_spec:
        print("Provide a session <target> or pass --latest to `rehitch transfer`.", file=sys.stderr)
        return 2
    if args.max_tokens is not None and args.max_tokens <= 0:
        print("`--max-tokens` must be a positive integer.", file=sys.stderr)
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
        include_reasoning=args.include_reasoning,
    )
    print(to_json(report) if args.json else format_transfer(report))
    if bool(getattr(args, "launch", False)) and not report.dry_run:
        return _run_launcher(launcher, report)
    return 0


def _handle_catalog(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    if args.catalog_command == "refresh":
        counts = active_engine.refresh_catalog(cwd_filter=args.cwd)
        if args.json:
            print(to_json({str(k): v for k, v in counts.items()}))
        else:
            print("\n".join(f"{k:12s} {v}" for k, v in counts.items()))
        return 0
    if args.limit <= 0:
        print("`--limit` must be a positive integer.", file=sys.stderr)
        return 2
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
        return _handle_list(args, active_engine)
    if cmd == "inspect":
        return _handle_inspect(args, active_engine)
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


def _resolve_cli_config(args: argparse.Namespace) -> tuple[RehitchConfig | None, str | None]:
    max_source_bytes = getattr(args, "max_source_bytes", None)
    max_records = getattr(args, "max_records", None)
    if max_source_bytes is not None and max_source_bytes <= 0:
        return None, "`--max-source-bytes` must be a positive integer."
    if max_records is not None and max_records <= 0:
        return None, "`--max-records` must be a positive integer."
    if max_source_bytes is None and max_records is None:
        return None, None
    overrides: dict[str, int] = {}
    if max_source_bytes is not None:
        overrides["max_source_bytes"] = max_source_bytes
    if max_records is not None:
        overrides["max_records"] = max_records
    return RehitchConfig(**overrides), None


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
        Optional TTY flag overriding `sys.stdin.isatty() and sys.stdout.isatty()`.


    Returns
    -------
    exit_code : int
        Exit code (`0` success, `1` domain error, `2` CLI/TTY error, `3` target conflict, `4` verification failure, `130` interrupt).


    Raises
    ------
    None.

    """

    try:
        args = parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    cli_config, config_err = _resolve_cli_config(args)
    if config_err is not None:
        print(config_err, file=sys.stderr)
        return 2

    try:
        if engine is not None:
            active_engine = engine
        else:
            builder = RehitchEngineBuilder()
            if cli_config is not None:
                builder = builder.with_config(cli_config)
            active_engine = builder.build()
        return _dispatch_command(args, active_engine, picker, launcher, is_tty)
    except AmbiguousSessionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        for cand in exc.candidates:
            print(f"  - {cand}", file=sys.stderr)
        return exc.exit_code
    except RehitchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
