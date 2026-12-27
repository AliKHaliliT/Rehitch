from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import PurePath
from typing import NamedTuple

from rehitch.core.config import RehitchConfig
from rehitch.core.logging import get_package_logger
from rehitch.domain.exceptions import RehitchError
from rehitch.domain.interfaces import IBundleArchiveStore, ICopyKeeper, IHarnessAdapter, IUpkeepStore
from rehitch.domain.schemas.bundles import ExportOptions
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.transfers import EarlierCopy, TransferOptions, TransferOutcome
from rehitch.domain.schemas.upkeep import BackupRecord, CleanOutcome, MoveRecord, StoredFile
from rehitch.services.bundles import BundleService
from rehitch.services.transfer import fingerprint_session

# A transfer that is still running writes its archive before the session that names it.
_YOUNG_ARCHIVE = timedelta(days=1)


class _Found(NamedTuple):
    move: MoveRecord
    in_the_way: str | None


def _parse_time(raw: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return datetime.max.replace(tzinfo=UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


class CopyService:

    """

    Remember what each transfer made, replace a copy nobody touched, and clean up what is left behind.


    Usage
    -----
    Call `settle` with the outcome of every transfer, and `clean` when the user asks for it.
    ```python
    outcome = transfer_service.transfer("11111111", None, options)
    outcome = copy_service.settle(outcome, options)
    ```

    """

    def __init__(
        self,
        *,
        adapters: Mapping[HarnessId, IHarnessAdapter],
        keepers: Mapping[HarnessId, ICopyKeeper],
        store: IUpkeepStore,
        bundle_service: BundleService,
        bundle_store: IBundleArchiveStore,
        config: RehitchConfig,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:

        """

        Bind the stores a copy can be in, and Rehitch's own records.


        Parameters
        ----------
        adapters : Mapping[HarnessId, IHarnessAdapter]
            Readers of the sessions.
        keepers : Mapping[HarnessId, ICopyKeeper]
            What can remove a session, per harness.
        store : IUpkeepStore
            Records of moves and backups.
        bundle_service : BundleService
            Writer of the backups.
        bundle_store : IBundleArchiveStore
            Reader of the backups.
        config : RehitchConfig
            Settings with the days a backup is kept.
        clock : Callable[[], datetime]
            Current time, with a time zone.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._adapters = dict(adapters)
        self._keepers = dict(keepers)
        self._store = store
        self._bundle_service = bundle_service
        self._bundle_store = bundle_store
        self._config = config
        self._clock = clock
        self._logger = get_package_logger("services.upkeep")

    def _find_earlier(self, outcome: TransferOutcome, turns: str | None, keeper: ICopyKeeper) -> _Found | None:
        wanted = (outcome.source_harness, outcome.source_session_id, outcome.target_harness, outcome.effective_cwd, turns)
        for move in reversed(self._store.read_moves()):
            key = (move.source_harness, move.source_session_id, move.target_harness, move.cwd, move.turns)
            if key != wanted or not keeper.holds(move.target_path):
                continue
            try:
                session = self._adapters[move.target_harness].read_session(move.target_path)
                if fingerprint_session(session) != move.fingerprint:
                    return _Found(move, "changed after it was made")
                return _Found(move, keeper.explain_use(move.target_session_id, move.target_path))
            except (RehitchError, OSError) as exc:
                return _Found(move, f"could not be checked ({exc})")
        return None

    def _back_up(self, move: MoveRecord) -> str:
        now = self._clock()
        name = f"{move.target_harness}-{move.target_session_id}-{now:%Y%m%d-%H%M%S}.rehitch"
        path = self._store.backup_path(name)
        self._bundle_service.export_session(move.target_path, move.target_harness, ExportOptions(output_path=path))
        # What the backup holds is compared, so a prompt typed in the meantime keeps the copy.
        _, stored, _ = self._bundle_store.read_bundle(path)
        if fingerprint_session(stored) != move.fingerprint:
            self._store.delete(path)
            raise RehitchError("it changed while it was backed up")
        self._store.record_backup(
            BackupRecord(
                file_name=name,
                source_harness=move.source_harness,
                source_session_id=move.source_session_id,
                target_harness=move.target_harness,
                target_session_id=move.target_session_id,
                made_at=now.isoformat(),
            )
        )
        return path

    def _replace(self, earlier: _Found, keeper: ICopyKeeper) -> EarlierCopy:
        move = earlier.move
        if earlier.in_the_way is not None:
            return EarlierCopy(state="kept", session_id=move.target_session_id, note=earlier.in_the_way)
        try:
            backup = self._back_up(move)
        except (RehitchError, OSError) as exc:
            return EarlierCopy(state="kept", session_id=move.target_session_id, note=f"could not be backed up ({exc})")
        try:
            keeper.remove_session(move.target_session_id, move.target_path)
        except (RehitchError, OSError) as exc:
            note = f"could not be removed ({exc})"
            return EarlierCopy(state="kept", session_id=move.target_session_id, backup_path=backup, note=note)
        return EarlierCopy(state="replaced", session_id=move.target_session_id, backup_path=backup)

    def settle(self, outcome: TransferOutcome, options: TransferOptions) -> TransferOutcome:

        """

        Remember a finished transfer, and with `replace` retire the copy an earlier one made.

        The new session is complete by now, so nothing that goes wrong here undoes it.


        Parameters
        ----------
        outcome : TransferOutcome
            Transfer that was verified, or planned by a dry run.
        options : TransferOptions
            Options the transfer ran with.


        Returns
        -------
        settled : TransferOutcome
            The same outcome, with what became of the earlier copy when `replace` was asked for.


        Raises
        ------
        None.

        """

        keeper = self._keepers.get(outcome.target_harness)
        turns = options.turns.label() if options.turns is not None else None
        if keeper is None or options.output_bundle_path is not None:
            return self._report(outcome, options, EarlierCopy(state="none"))
        earlier = self._find_earlier(outcome, turns, keeper) if options.replace else None
        if outcome.dry_run:
            if earlier is None:
                return self._report(outcome, options, EarlierCopy(state="none"))
            state = "planned" if earlier.in_the_way is None else "kept"
            planned = EarlierCopy(state=state, session_id=earlier.move.target_session_id, note=earlier.in_the_way)
            return self._report(outcome, options, planned)
        if not keeper.holds(outcome.target_path):
            # OpenCode is not installed, so the new session waits in a file and the old one is still the one in use.
            return self._report(outcome, options, EarlierCopy(state="none"))
        self._remember(outcome, turns)
        if earlier is None:
            return self._report(outcome, options, EarlierCopy(state="none"))
        copy = self._replace(earlier, keeper)
        for _, file in self._split_backups()[0]:
            self._delete(file)
        return self._report(outcome, options, copy)

    @staticmethod
    def _report(outcome: TransferOutcome, options: TransferOptions, copy: EarlierCopy) -> TransferOutcome:
        return outcome.model_copy(update={"earlier_copy": copy}) if options.replace else outcome

    def _remember(self, outcome: TransferOutcome, turns: str | None) -> None:
        move = MoveRecord(
            source_harness=outcome.source_harness,
            source_session_id=outcome.source_session_id,
            target_harness=outcome.target_harness,
            target_session_id=outcome.target_session_id,
            target_path=outcome.target_path,
            cwd=outcome.effective_cwd,
            turns=turns,
            fingerprint=outcome.fingerprint,
            moved_at=self._clock().isoformat(),
        )
        try:
            self._store.record_move(move)
        except OSError as exc:
            self._logger.warning("Could not record the transfer, so `--replace` will not find it: %s", exc)

    def _delete(self, file: StoredFile) -> bool:
        try:
            self._store.delete(file.path)
        except OSError as exc:
            self._logger.warning("Could not delete %s: %s", file.path, exc)
            return False
        return True

    def _split_backups(self) -> tuple[list[tuple[BackupRecord, StoredFile]], list[tuple[BackupRecord, StoredFile]]]:
        backups = self._store.read_backups()
        newest = {
            (record.source_harness, record.source_session_id, record.target_harness): record.file_name
            for record, _ in sorted(backups, key=lambda pair: _parse_time(pair[0].made_at))
        }
        days = self._config.backup_days
        now = self._clock()
        old: list[tuple[BackupRecord, StoredFile]] = []
        kept: list[tuple[BackupRecord, StoredFile]] = []
        for record, file in backups:
            last = newest[record.source_harness, record.source_session_id, record.target_harness] == record.file_name
            limit = timedelta(days=max(days, self._config.last_backup_days) if last else days)
            (old if now - _parse_time(record.made_at) > limit else kept).append((record, file))
        return old, kept

    def _find_used(self, names: list[str]) -> tuple[set[str], tuple[str, ...]]:
        used: set[str] = set()
        try:
            used |= self._store.find_mentions(names)
            for keeper in self._keepers.values():
                used |= keeper.find_mentions([name for name in names if name not in used])
        except (RehitchError, OSError) as exc:
            return set(names), (f"Every archive is kept, because not all sessions could be searched. {exc}",)
        return used, ()

    def clean(self, *, delete: bool) -> CleanOutcome:

        """

        Find the backups past their time and the archives no session mentions, and delete them if asked.


        Parameters
        ----------
        delete : bool
            Whether to delete what was found, or only to list it.


        Returns
        -------
        outcome : CleanOutcome
            Files that go and files that stay.


        Raises
        ------
        None.

        """

        old, kept = self._split_backups()
        archives = self._store.list_archives()
        names = {PurePath(file.path).name: file for file in archives}
        used, notes = self._find_used(list(names)) if names else (set[str](), ())
        now = self._clock()
        young = {name for name, file in names.items() if now - _parse_time(file.made_at) < _YOUNG_ARCHIVE}
        removable = [file for _, file in old] + [file for name, file in names.items() if name not in used | young]
        staying = [file for _, file in kept] + [file for name, file in names.items() if name in used | young]
        if delete:
            failed = [file for file in removable if not self._delete(file)]
            removable = [file for file in removable if file not in failed]
            staying += failed
        return CleanOutcome(removable=tuple(removable), kept=tuple(staying), deleted=delete, notes=notes)
