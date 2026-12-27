import argparse
import io
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from rehitch.adapters.filesystem import find_program, resolve_paths
from rehitch.core.config import SETTINGS_FILE_NAME, RehitchConfig, load_settings
from rehitch.domain.exceptions import (
    AmbiguousSessionError,
    RehitchError,
    SessionNotFoundError,
    WorkspaceResolutionError,
)
from rehitch.domain.schemas.bundles import ExportFormat
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.facade.cli.parser import parse_args
from rehitch.facade.cli.picker import prompt_import_workspace, select_transfer_interactively
from rehitch.facade.cli.plain_text import plain_line
from rehitch.facade.cli.presenter import (
    format_bundle_inspect,
    format_clean,
    format_export,
    format_import,
    format_inspect,
    format_providers,
    format_sessions,
    format_skill_init,
    format_transfer,
    to_json,
)
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder
from rehitch.facade.schemas import ImportReport, SessionSummaryReport, TransferReport

PickerFn = Callable[[Sequence[SessionSummaryReport], str | None], tuple[SessionSummaryReport, HarnessId] | None]
WorkspacePromptFn = Callable[[str | None, str, str | None, str | None, str], tuple[str, bool] | None]
LauncherFn = Callable[[str], int]


def _speak_utf8() -> None:
    # Session text rarely fits a Windows code page, and whoever reads the pipe expects UTF-8 JSON.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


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
        executable = find_program(tokens[0])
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


def _run_launcher(launcher: LauncherFn | None, report: TransferReport | ImportReport) -> int:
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


def _is_bundle(path: Path) -> bool:
    if not path.is_file():
        return False
    # Some uploads refuse an ending they do not know, so a bundle that was renamed to .zip is one as well.
    with path.open("rb") as handle:
        return path.suffix.lower() == ".rehitch" or handle.read(4) == b"PK\x03\x04"


def _handle_inspect(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    if args.latest and args.target:
        print("Pass either a session <target> or --latest to `rehitch inspect`, not both.", file=sys.stderr)
        return 2
    target = "--latest" if args.latest else args.target
    if not target:
        print("Provide a session <target> or pass --latest to `rehitch inspect`.", file=sys.stderr)
        return 2
    if not args.latest and _is_bundle(Path(target)):
        bundle_report = active_engine.inspect_bundle(target)
        print(to_json(bundle_report) if args.json else format_bundle_inspect(bundle_report))
        return 0
    inspected = active_engine.inspect(
        target,
        harness=args.harness,
        cwd=args.cwd,
        verbose=bool(args.verbose),
        list_turns=bool(args.turns),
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
        files=args.files,
        turns=args.turns,
        replace=bool(args.replace),
    )
    print(to_json(report) if args.json else format_transfer(report))
    if bool(getattr(args, "launch", False)) and not report.dry_run:
        return _run_launcher(launcher, report)
    return 0


def _resolve_export_output_path(
    raw_output: str | None,
    source_spec: str,
    source_harness: HarnessId | None,
    cwd_filter: str | None,
    active_engine: RehitchEngine,
    export_format: ExportFormat,
) -> str:
    if raw_output and not Path(raw_output).is_dir():
        return raw_output
    inspected = active_engine.inspect(source_spec, harness=source_harness, cwd=cwd_filter)
    short_id = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in inspected.session_id[:12]) or "session"
    # The export adds every other ending, since that of an ATIF file depends on whether the session holds files.
    ending = ".rehitch" if export_format == "rehitch" else ""
    filename = f"rehitch-{inspected.harness}-{short_id}{ending}"
    base_dir = Path(raw_output) if raw_output else Path.cwd()
    return str(base_dir / filename)


def _handle_export(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    if args.latest and args.target:
        print("Pass either a session <target> or --latest to `rehitch export`, not both.", file=sys.stderr)
        return 2
    source_spec = "--latest" if args.latest else args.target
    if not source_spec:
        print("Provide a session <target> or pass --latest to `rehitch export`.", file=sys.stderr)
        return 2
    output_path = _resolve_export_output_path(
        args.output_path,
        source_spec,
        args.source_harness,
        args.cwd,
        active_engine,
        args.export_format,
    )
    report = active_engine.export_session(
        source_spec=source_spec,
        output_path=output_path,
        source_harness=args.source_harness,
        cwd_filter=args.cwd,
        include_native=not bool(args.canonical_only),
        include_memories=not bool(args.no_memories),
        exclude_current_turn=bool(args.exclude_current_turn),
        dry_run=bool(args.dry_run),
        overwrite=bool(args.overwrite),
        redact=bool(args.redact),
        turns=args.turns,
        export_format=args.export_format,
        shorten=bool(args.short),
    )
    print(to_json(report) if args.json else format_export(report))
    return 0


def _run_import_call(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    cwd_override: str | None,
    create_cwd: bool,
) -> ImportReport:
    return active_engine.import_bundle(
        args.bundle,
        target_harness=args.target_harness,
        cwd_override=cwd_override,
        create_cwd=create_cwd,
        mode=args.mode,
        preserve_session_id=bool(args.preserve_session_id),
        sync_memories=bool(args.sync_memories),
        dry_run=bool(args.dry_run),
        max_tokens=args.max_tokens,
        output_bundle_path=args.output_bundle,
        allow_untested_cli=bool(args.allow_untested_cli),
        include_reasoning=args.include_reasoning,
        files=args.files,
    )


def _handle_import(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    launcher: LauncherFn | None,
    workspace_prompt: WorkspacePromptFn | None,
    is_tty: bool | None,
) -> int:
    if args.inspect:
        inspected = active_engine.inspect_bundle(args.bundle)
        print(to_json(inspected) if args.json else format_bundle_inspect(inspected))
        return 0
    if args.max_tokens is not None and args.max_tokens <= 0:
        print("`--max-tokens` must be a positive integer.", file=sys.stderr)
        return 2
    tty_ok = (sys.stdin.isatty() and sys.stdout.isatty()) if is_tty is None else is_tty
    try:
        report = _run_import_call(args, active_engine, args.cwd_override, bool(args.create_cwd))
    except WorkspaceResolutionError as exc:
        if args.cwd_override or args.json or (not tty_ok and workspace_prompt is None):
            raise
        ask_fn = workspace_prompt or prompt_import_workspace
        selection = ask_fn(exc.source_cwd, exc.source_os, exc.git_remote, exc.git_branch, str(Path.cwd()))
        if selection is None:
            return 2
        chosen_cwd, should_create = selection
        report = _run_import_call(args, active_engine, chosen_cwd, should_create or bool(args.create_cwd))

    print(to_json(report) if args.json else format_import(report))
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


def _handle_providers(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    statuses = active_engine.providers()
    print(to_json(statuses) if args.json else format_providers(statuses))
    return 0


def _handle_clean(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    cleaned = active_engine.clean(delete=bool(args.yes))
    print(to_json(cleaned) if args.json else format_clean(cleaned))
    return 0


def _handle_init(args: argparse.Namespace, active_engine: RehitchEngine) -> int:
    init_report = active_engine.init_skills(uninstall=bool(args.uninstall), dry_run=bool(args.dry_run))
    print(to_json(init_report) if args.json else format_skill_init(init_report))
    return 0


_PLAIN_COMMANDS: dict[str, Callable[[argparse.Namespace, RehitchEngine], int]] = {
    "providers": _handle_providers,
    "list": _handle_list,
    "inspect": _handle_inspect,
    "export": _handle_export,
    "catalog": _handle_catalog,
    "clean": _handle_clean,
    "init": _handle_init,
}


def _dispatch_command(
    args: argparse.Namespace,
    active_engine: RehitchEngine,
    picker: PickerFn | None,
    launcher: LauncherFn | None,
    workspace_prompt: WorkspacePromptFn | None,
    is_tty: bool | None,
) -> int:
    cmd = args.command
    if cmd is None:
        return _handle_interactive(args, active_engine, picker, launcher, is_tty)
    if cmd in _PLAIN_COMMANDS:
        return _PLAIN_COMMANDS[cmd](args, active_engine)
    if cmd == "transfer":
        return _handle_transfer(args, active_engine, launcher)
    if cmd == "import":
        return _handle_import(args, active_engine, launcher, workspace_prompt, is_tty)
    return 2


def _limit_overrides(args: argparse.Namespace) -> tuple[dict[str, int], str | None]:
    overrides: dict[str, int] = {}
    for name in ("max_source_bytes", "max_records"):
        value = getattr(args, name, None)
        if value is None:
            continue
        if value <= 0:
            return {}, f"`--{name.replace('_', '-')}` must be a positive integer."
        overrides[name] = value
    return overrides, None


def _load_cli_config(overrides: dict[str, int]) -> RehitchConfig:
    try:
        return load_settings(resolve_paths().rehitch_data_dir / SETTINGS_FILE_NAME, **overrides)
    except ValueError as exc:
        raise RehitchError(str(exc)) from exc


def main(
    argv: Sequence[str] | None = None,
    *,
    engine: RehitchEngine | None = None,
    picker: PickerFn | None = None,
    launcher: LauncherFn | None = None,
    workspace_prompt: WorkspacePromptFn | None = None,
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
    workspace_prompt : WorkspacePromptFn | None
        Optional interactive workspace recovery callback invoked during `rehitch import`.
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

    _speak_utf8()
    try:
        args = parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    overrides, config_err = _limit_overrides(args)
    if config_err is not None:
        print(config_err, file=sys.stderr)
        return 2

    try:
        if engine is not None:
            active_engine = engine
        else:
            active_engine = RehitchEngineBuilder().with_config(_load_cli_config(overrides)).build()
        return _dispatch_command(args, active_engine, picker, launcher, workspace_prompt, is_tty)
    except AmbiguousSessionError as exc:
        print(f"error: {plain_line(str(exc))}", file=sys.stderr)
        for cand in exc.candidates:
            print(f"  - {plain_line(str(cand))}", file=sys.stderr)
        return exc.exit_code
    except RehitchError as exc:
        print(f"error: {plain_line(str(exc))}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"error: {plain_line(str(exc))}", file=sys.stderr)
        return 1
