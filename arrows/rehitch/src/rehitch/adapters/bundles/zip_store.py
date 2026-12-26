import io
import zipfile
import zlib
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from rehitch.adapters.filesystem import is_safe_relpath, read_bounded_bytes
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError, RehitchError, TargetConflictError
from rehitch.domain.interfaces import IBundleArchiveStore, ITransactionJournal
from rehitch.domain.schemas.bundles import (
    CANONICAL_ENTRY_NAME,
    MANIFEST_ENTRY_NAME,
    BundleEntryDigest,
    BundleManifest,
    NativePayloadFile,
    NativeSessionPackage,
    serialize_canonical_session,
)
from rehitch.domain.schemas.sessions import CanonicalSession

_FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)
_MAX_ARCHIVE_ENTRIES = 10_000
_MAX_MANIFEST_BYTES = 16_777_216
_UNIX_MODE_MASK = 0o170000
_UNIX_SYMLINK_MODE = 0o120000
_ENCRYPTED_FLAG = 0x1
_MAX_LISTED_ERRORS = 20
# What zipfile and zlib raise for an archive with flipped, missing, or foreign bytes.
_ZIP_DAMAGE = (zipfile.BadZipFile, zlib.error, NotImplementedError, ValueError)


def _describe_invalid(exc: UnicodeDecodeError | ValidationError) -> str:
    # pydantic lists every error with its input, so a bundle of a few kilobytes could print hundreds of megabytes.
    if isinstance(exc, ValidationError) and exc.error_count() > _MAX_LISTED_ERRORS:
        return f"{exc.error_count()} values do not fit the format"
    return str(exc)


def _validate_arcname(arcname: str) -> None:
    if not is_safe_relpath(arcname):
        raise CorruptSessionError(f"Unsafe archive entry path, refused as path traversal: {arcname!r}")


def _validate_entry_paths(entries: Sequence[BundleEntryDigest]) -> None:
    for entry in entries:
        _validate_arcname(entry.arcname)
        if entry.relpath is not None and not is_safe_relpath(entry.relpath):
            raise CorruptSessionError(
                f"Unsafe relpath for bundle entry '{entry.arcname}', refused as path traversal: {entry.relpath!r}"
            )


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    unix_mode = (info.external_attr >> 16) & _UNIX_MODE_MASK
    return unix_mode == _UNIX_SYMLINK_MODE


def _read_bounded_member(
    zf: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    max_bytes: int,
) -> bytes:
    if info.file_size > max_bytes:
        raise CorruptSessionError(
            f"Archive entry '{info.filename}' exceeds size bound ({info.file_size} > {max_bytes})."
        )
    try:
        with zf.open(info, "r") as handle:
            data = handle.read(max_bytes + 1)
    except _ZIP_DAMAGE as exc:
        raise CorruptSessionError(
            f"Archive entry '{info.filename}' is damaged ({exc}). Copy the bundle again or export it once more."
        ) from exc
    if len(data) > max_bytes:
        raise CorruptSessionError(
            f"Archive entry '{info.filename}' decompressed beyond {max_bytes} bytes."
        )
    return data


def _validate_archive_structure(
    zf: zipfile.ZipFile,
    max_total_bytes: int,
) -> dict[str, zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > _MAX_ARCHIVE_ENTRIES:
        raise CorruptSessionError(f"Archive contains too many entries ({len(infos)} > {_MAX_ARCHIVE_ENTRIES}).")
    by_name: dict[str, zipfile.ZipInfo] = {}
    declared_total = 0
    for info in infos:
        raw_orig = (
            info.orig_filename[:-1]
            if info.is_dir() and info.orig_filename.endswith("/")
            else info.orig_filename
        )
        _validate_arcname(raw_orig)
        raw_name = info.filename[:-1] if info.is_dir() else info.filename
        _validate_arcname(raw_name)
        if _is_zip_symlink(info):
            raise CorruptSessionError(f"Refusing symlink archive member: {info.filename}")
        if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED} or info.flag_bits & _ENCRYPTED_FLAG:
            raise CorruptSessionError(f"Archive entry '{info.filename}' is packed in a way no export uses.")
        if info.is_dir():
            continue
        if info.filename in by_name:
            raise CorruptSessionError(f"Duplicate archive entry: {info.filename}")
        declared_total += max(0, info.file_size)
        if declared_total > max_total_bytes:
            raise CorruptSessionError(
                f"Archive declared uncompressed size exceeds bound ({declared_total} > {max_total_bytes})."
            )
        by_name[info.filename] = info
    return by_name


def _write_deterministic_entry(zf: zipfile.ZipFile, arcname: str, data: bytes) -> None:
    _validate_arcname(arcname)
    info = zipfile.ZipInfo(filename=arcname, date_time=_FIXED_ZIP_DATE)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    zf.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def _verify_entry_digest(entry: BundleEntryDigest, data: bytes) -> None:
    if len(data) != entry.byte_size:
        raise CorruptSessionError(
            f"Bundle entry '{entry.arcname}' size mismatch ({len(data)} != {entry.byte_size})."
        )
    actual_sha = sha256(data).hexdigest()
    if actual_sha != entry.sha256:
        raise CorruptSessionError(
            f"Bundle entry '{entry.arcname}' SHA-256 mismatch (archive modified or corrupted)."
        )


def _parse_manifest_from_zip(
    zf: zipfile.ZipFile,
    by_name: dict[str, zipfile.ZipInfo],
) -> BundleManifest:
    manifest_info = by_name.get(MANIFEST_ENTRY_NAME)
    if manifest_info is None:
        raise CorruptSessionError(f"Bundle archive missing required '{MANIFEST_ENTRY_NAME}'.")
    raw_manifest = _read_bounded_member(zf, manifest_info, _MAX_MANIFEST_BYTES)
    try:
        manifest = BundleManifest.model_validate_json(raw_manifest.decode("utf-8"))
    except (UnicodeDecodeError, ValidationError) as exc:
        raise CorruptSessionError(f"Invalid bundle manifest: {_describe_invalid(exc)}") from exc
    _validate_entry_paths(manifest.entries)
    return manifest


def _assemble_native_package(
    manifest: BundleManifest,
    entry_bytes: dict[str, bytes],
) -> NativeSessionPackage | None:
    if not manifest.includes_native:
        return None
    files: list[NativePayloadFile] = []
    for entry in manifest.entries:
        if entry.role == "canonical":
            continue
        files.append(
            NativePayloadFile(
                arcname=entry.arcname,
                role=entry.role,
                sidecar_kind=entry.sidecar_kind or "sidecar",
                relpath=entry.relpath,
                data=entry_bytes[entry.arcname],
            )
        )
    if not any(f.role == "native_primary" for f in files):
        raise CorruptSessionError("Hybrid bundle declares native payload but lacks a primary native file.")
    return NativeSessionPackage(
        harness=manifest.source_harness,
        session_id=manifest.source_session_id,
        source_cwd=manifest.source_cwd,
        files=tuple(files),
    )


class ZipBundleArchiveStore(IBundleArchiveStore):

    """

    Deterministic, SHA-256 verified ZIP archive codec implementing `IBundleArchiveStore`.


    Usage
    -----
    Construct with `RehitchConfig` bounds and pass into `BundleService` or
    `RehitchEngineBuilder.with_bundle_store`.
    ```python
    from rehitch.adapters.bundles import ZipBundleArchiveStore
    from rehitch.core.config import RehitchConfig

    store = ZipBundleArchiveStore(RehitchConfig())
    ```

    """

    def __init__(self, config: RehitchConfig | None = None) -> None:

        """

        Configure archive byte limits from `RehitchConfig`.


        Parameters
        ----------
        config : RehitchConfig | None
            Runtime byte bounds governing maximum archive and decompressed member sizes.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._config = config or RehitchConfig()
        self._max_total_bytes = self._config.max_source_bytes * 2

    def pack_bundle(
        self,
        manifest: BundleManifest,
        canonical_session: CanonicalSession,
        native_package: NativeSessionPackage | None,
    ) -> bytes:

        """

        Build a `.rehitch` ZIP in memory and hold it to the checks an import makes.


        Parameters
        ----------
        manifest : BundleManifest
            Pre-built manifest containing SHA-256 digests for every payload member.
        canonical_session : CanonicalSession
            Canonical session written at `canonical.json`.
        native_package : NativeSessionPackage | None
            Optional raw native files written under `native/`.


        Returns
        -------
        archive : bytes
            Content of the finished archive.


        Raises
        ------
        CorruptSessionError
            When payload digests disagree with `manifest.entries` or an entry path is unsafe.

        """

        _validate_entry_paths(manifest.entries)
        canonical_bytes = serialize_canonical_session(canonical_session)
        payload_map: dict[str, bytes] = {CANONICAL_ENTRY_NAME: canonical_bytes}
        if native_package is not None:
            for item in native_package.files:
                if item.arcname in payload_map or item.arcname == MANIFEST_ENTRY_NAME:
                    raise CorruptSessionError(f"Duplicate or reserved archive entry: {item.arcname}")
                payload_map[item.arcname] = item.data

        manifest_names = {entry.arcname for entry in manifest.entries}
        if manifest_names != set(payload_map.keys()):
            raise CorruptSessionError("Manifest entries do not match provided bundle payload files.")
        for entry in manifest.entries:
            _verify_entry_digest(entry, payload_map[entry.arcname])

        manifest_bytes = manifest.model_dump_json(indent=2).encode("utf-8")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            _write_deterministic_entry(zf, MANIFEST_ENTRY_NAME, manifest_bytes)
            for arcname in sorted(payload_map.keys()):
                _write_deterministic_entry(zf, arcname, payload_map[arcname])
        archive_bytes = buf.getvalue()
        self._refuse_what_an_import_refuses(archive_bytes)
        return archive_bytes

    def refuse_taken_path(self, path: str) -> None:

        """

        Refuse an output path that a file has already, as writing the bundle would.


        Parameters
        ----------
        path : str
            Destination `.rehitch` file path.


        Returns
        -------
        None.


        Raises
        ------
        TargetConflictError
            When something exists at `path`.

        """

        if Path(path).exists() or Path(path).is_symlink():
            raise TargetConflictError(f"Target path already exists: {path}")

    def write_bundle(
        self,
        path: str,
        manifest: BundleManifest,
        canonical_session: CanonicalSession,
        native_package: NativeSessionPackage | None,
        journal: ITransactionJournal,
        *,
        overwrite: bool = False,
    ) -> tuple[int, str]:

        """

        Serialize `manifest`, `canonical_session`, and optional `native_package` atomically to a `.rehitch` ZIP.


        Parameters
        ----------
        path : str
            Destination `.rehitch` archive path.
        manifest : BundleManifest
            Pre-built manifest containing SHA-256 digests for every payload member.
        canonical_session : CanonicalSession
            Canonical session written at `canonical.json`.
        native_package : NativeSessionPackage | None
            Optional raw native files written under `native/`.
        journal : ITransactionJournal
            Transactional filesystem journal committing or rolling back the output file.
        overwrite : bool
            When true, replace an existing bundle file safely with rollback backup.


        Returns
        -------
        written : tuple[int, str]
            Archive byte length and lowercase SHA-256 hex digest of the written ZIP bytes.


        Raises
        ------
        None.

        """

        archive_bytes = self.pack_bundle(manifest, canonical_session, native_package)
        if overwrite:
            journal.replace_bytes_with_backup(path, archive_bytes)
        else:
            journal.write_bytes_exclusive(path, archive_bytes)
        return len(archive_bytes), sha256(archive_bytes).hexdigest()

    def _refuse_what_an_import_refuses(self, archive_bytes: bytes) -> None:
        # Told now, the user still has the session at hand. An import would say it on the other machine.
        try:
            with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
                _parse_manifest_from_zip(zf, _validate_archive_structure(zf, self._max_total_bytes))
        except CorruptSessionError as exc:
            raise RehitchError(
                f"No import would accept this bundle. {exc} Export with --canonical-only to leave the original files "
                "out, or raise --max-source-bytes here and for the import."
            ) from exc

    def _open_verified_zip(self, path: str) -> tuple[bytes, zipfile.ZipFile, dict[str, zipfile.ZipInfo]]:
        raw_bytes, _ = read_bounded_bytes(
            Path(path),
            max_source_bytes=self._max_total_bytes,
            reject_symlink=True,
        )
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r")
        except _ZIP_DAMAGE as exc:
            raise CorruptSessionError(f"Not a valid `.rehitch` ZIP archive: {path}") from exc
        try:
            by_name = _validate_archive_structure(zf, self._max_total_bytes)
        except BaseException:
            zf.close()
            raise
        return raw_bytes, zf, by_name

    def read_manifest(self, path: str) -> BundleManifest:

        """

        Read and structurally validate `manifest.json` from a `.rehitch` archive without extracting payloads.


        Parameters
        ----------
        path : str
            Path to an existing `.rehitch` ZIP file.


        Returns
        -------
        BundleManifest
            Validated manifest metadata and entry digests.


        Raises
        ------
        None.

        """

        _, zf, by_name = self._open_verified_zip(path)
        with zf:
            return _parse_manifest_from_zip(zf, by_name)

    def read_bundle(
        self,
        path: str,
    ) -> tuple[BundleManifest, CanonicalSession, NativeSessionPackage | None]:

        """

        Read, verify every entry SHA-256 digest, and parse a `.rehitch` archive in full.


        Parameters
        ----------
        path : str
            Path to an existing `.rehitch` ZIP file.


        Returns
        -------
        loaded : tuple[BundleManifest, CanonicalSession, NativeSessionPackage | None]
            Verified manifest, parsed canonical session, and optional raw native session package.


        Raises
        ------
        CorruptSessionError
            When archive structure, entry completeness, SHA-256 digests, or JSON schemas fail validation.

        """

        _, zf, by_name = self._open_verified_zip(path)
        with zf:
            manifest = _parse_manifest_from_zip(zf, by_name)
            expected_names = {MANIFEST_ENTRY_NAME, *(entry.arcname for entry in manifest.entries)}
            actual_names = set(by_name.keys())
            if actual_names != expected_names:
                missing = sorted(expected_names - actual_names)
                extra = sorted(actual_names - expected_names)
                raise CorruptSessionError(
                    f"Archive entries disagree with manifest (missing={missing}, unexpected={extra})."
                )

            entry_bytes: dict[str, bytes] = {}
            remaining = self._max_total_bytes
            for entry in manifest.entries:
                data = _read_bounded_member(zf, by_name[entry.arcname], remaining)
                remaining -= len(data)
                _verify_entry_digest(entry, data)
                entry_bytes[entry.arcname] = data

        raw_canonical = entry_bytes.get(CANONICAL_ENTRY_NAME)
        if raw_canonical is None:
            raise CorruptSessionError(f"Bundle archive missing required '{CANONICAL_ENTRY_NAME}'.")
        try:
            canonical = CanonicalSession.model_validate_json(raw_canonical.decode("utf-8"))
        except (UnicodeDecodeError, ValidationError) as exc:
            raise CorruptSessionError(f"Invalid canonical session in bundle: {_describe_invalid(exc)}") from exc

        native_pkg = _assemble_native_package(manifest, entry_bytes)
        return manifest, canonical, native_pkg
