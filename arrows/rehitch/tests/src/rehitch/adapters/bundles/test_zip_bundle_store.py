import io
import json
import zipfile
from hashlib import sha256
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.bundles import ZipBundleArchiveStore
from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError, RehitchError, TargetConflictError
from rehitch.domain.schemas.bundles import (
    CANONICAL_ENTRY_NAME,
    MANIFEST_ENTRY_NAME,
    BundleEntryDigest,
    BundleManifest,
    GitContextHint,
    NativePayloadFile,
    NativeSessionPackage,
    serialize_canonical_session,
)
from rehitch.domain.schemas.events import AssistantMessageEvent, UserMessageEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession


def _sample_session() -> CanonicalSession:
    prov_u = ProvenanceRef(
        source_harness="claude",
        source_session_id="11111111-1111-4111-8111-111111111111",
        record_index=0,
        native_record_type="user",
    )
    prov_a = ProvenanceRef(
        source_harness="claude",
        source_session_id="11111111-1111-4111-8111-111111111111",
        record_index=1,
        native_record_type="assistant",
    )
    return CanonicalSession(
        session_id="11111111-1111-4111-8111-111111111111",
        source_harness="claude",
        source_path="/workspace/demo/11111111-1111-4111-8111-111111111111.jsonl",
        source_sha256="a" * 64,
        cwd="/workspace/demo",
        title="Demo Session",
        started_at="2026-12-20T10:00:00.000Z",
        updated_at="2026-12-20T10:01:00.000Z",
        primary_model="claude-sonnet-5-5",
        git_branch="main",
        events=(
            UserMessageEvent(text="Fix bug", turn_index=0, timestamp="2026-12-20T10:00:00.000Z", provenance=prov_u),
            AssistantMessageEvent(
                text="Fixed.",
                model="claude-sonnet-5-5",
                turn_index=0,
                timestamp="2026-12-20T10:01:00.000Z",
                provenance=prov_a,
            ),
        ),
        raw_record_count=2,
    )


def _build_manifest(
    session: CanonicalSession,
    native_pkg: NativeSessionPackage | None,
) -> BundleManifest:
    canon_bytes = serialize_canonical_session(session)
    entries = [
        BundleEntryDigest(
            arcname=CANONICAL_ENTRY_NAME,
            sha256=sha256(canon_bytes).hexdigest(),
            byte_size=len(canon_bytes),
            role="canonical",
        )
    ]
    if native_pkg is not None:
        entries.extend(
            BundleEntryDigest(
                arcname=item.arcname,
                sha256=sha256(item.data).hexdigest(),
                byte_size=len(item.data),
                role=item.role,
                sidecar_kind=item.sidecar_kind,
                relpath=item.relpath,
            )
            for item in sorted(native_pkg.files, key=lambda f: f.arcname)
        )
    return BundleManifest(
        mode="hybrid" if native_pkg is not None else "canonical",
        source_harness=session.source_harness,
        source_session_id=session.session_id,
        source_os="linux",
        source_cwd=session.cwd,
        title=session.title,
        primary_model=session.primary_model,
        exported_at="2026-12-22T10:00:00.000Z",
        rehitch_version="0.0.1",
        git=GitContextHint(remote_url="https://github.com/example/demo.git", branch="main"),
        includes_native=native_pkg is not None,
        includes_memories=True,
        includes_opaque_signatures=native_pkg is not None,
        entries=tuple(entries),
    )


def _package_with_plan(session: CanonicalSession, arcname: str, relpath: str | None) -> NativeSessionPackage:
    return NativeSessionPackage(
        harness="claude",
        session_id=session.session_id,
        source_cwd=session.cwd,
        files=(
            NativePayloadFile(
                arcname="native/claude/primary.jsonl",
                role="native_primary",
                sidecar_kind="primary",
                data=b'{"type":"user"}\n',
            ),
            NativePayloadFile(
                arcname=arcname,
                role="artifact",
                sidecar_kind="plan",
                relpath=relpath,
                data=b"# Plan",
            ),
        ),
    )


def _write_unchecked(path: Path, session: CanonicalSession, package: NativeSessionPackage) -> None:
    # The archive an attacker writes, with every digest right and no check on any name.
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(MANIFEST_ENTRY_NAME, _build_manifest(session, package).model_dump_json())
        zf.writestr(CANONICAL_ENTRY_NAME, serialize_canonical_session(session))
        for item in package.files:
            info = zipfile.ZipInfo("placeholder")
            info.filename = item.arcname
            zf.writestr(info, item.data)


_HOSTILE_NAMES = (
    ("native/claude/plans/plan.md", "../plan.md"),
    ("native/claude/plans/plan.md", "sub/../../plan.md"),
    ("native/claude/plans/plan.md", "/plan.md"),
    ("native/claude/plans/plan.md", "sub\\plan.md"),
    ("native/claude/plans/plan.md", "D:plan.md"),
    ("native/claude/plans/plan.md", "sub/plan.md:stream"),
    ("native/claude/plans/plan.md", "plan\x00.md"),
    ("native/claude/plans/plan.md", ""),
    # With no relpath the Claude packer takes the last segment of the arcname as the file name.
    ("native/claude/plans/D:plan.md", None),
    ("native/claude/D:plans/plan.md", None),
)


@pytest.mark.parametrize(("arcname", "relpath"), _HOSTILE_NAMES)
def test_file_name_that_could_leave_its_folder_is_refused_on_read_and_on_write(
    tmp_path: Path, arcname: str, relpath: str | None
) -> None:
    store = ZipBundleArchiveStore(RehitchConfig())
    session = _sample_session()
    package = _package_with_plan(session, arcname, relpath)
    received = tmp_path / "received.rehitch"
    _write_unchecked(received, session, package)
    with pytest.raises(CorruptSessionError, match="path traversal"):
        store.read_manifest(str(received))
    with pytest.raises(CorruptSessionError, match="path traversal"):
        store.read_bundle(str(received))

    exported = tmp_path / "exported.rehitch"
    with pytest.raises(CorruptSessionError, match="path traversal"):
        store.write_bundle(
            str(exported), _build_manifest(session, package), session, package, FileTransactionJournal(tmp_path / "archives")
        )
    assert not exported.exists()


def test_plain_name_and_absent_relpath_survive_the_name_check(tmp_path: Path) -> None:
    store = ZipBundleArchiveStore(RehitchConfig())
    session = _sample_session()
    package = _package_with_plan(session, "native/claude/plans/notes..old é.md", "attachments/notes..old é.md")
    bundle = tmp_path / "plain.rehitch"
    journal = FileTransactionJournal(tmp_path / "archives")
    store.write_bundle(str(bundle), _build_manifest(session, package), session, package, journal)
    journal.commit()
    _, _, loaded = store.read_bundle(str(bundle))
    assert loaded is not None
    assert {item.sidecar_kind: item.relpath for item in loaded.files} == {
        "primary": None,
        "plan": "attachments/notes..old é.md",
    }


def test_zip_bundle_store_round_trips_hybrid_and_canonical_archives(tmp_path: Path) -> None:
    store = ZipBundleArchiveStore(RehitchConfig())
    session = _sample_session()
    native_pkg = NativeSessionPackage(
        harness="claude",
        session_id=session.session_id,
        source_cwd=session.cwd,
        files=(
            NativePayloadFile(
                arcname="native/claude/primary.jsonl",
                role="native_primary",
                sidecar_kind="primary",
                relpath="11111111-1111-4111-8111-111111111111.jsonl",
                data=b'{"type":"user"}\n',
            ),
        ),
    )
    manifest = _build_manifest(session, native_pkg)
    out_a = tmp_path / "hybrid_a.rehitch"
    out_b = tmp_path / "hybrid_b.rehitch"

    j1 = FileTransactionJournal(tmp_path / "archives")
    size_a, digest_a = store.write_bundle(str(out_a), manifest, session, native_pkg, j1)
    j1.commit()

    j2 = FileTransactionJournal(tmp_path / "archives")
    size_b, digest_b = store.write_bundle(str(out_b), manifest, session, native_pkg, j2)
    j2.commit()

    assert size_a == size_b > 0
    assert digest_a == digest_b

    # Exclusive creation refuses overwrite unless overwrite=True.
    j3 = FileTransactionJournal(tmp_path / "archives")
    with pytest.raises(TargetConflictError):
        store.write_bundle(str(out_a), manifest, session, native_pkg, j3, overwrite=False)
    j3.rollback()

    # Read manifest & full bundle back verbatim.
    read_m = store.read_manifest(str(out_a))
    assert read_m == manifest
    loaded_m, loaded_s, loaded_n = store.read_bundle(str(out_a))
    assert loaded_m == manifest
    assert loaded_s == session
    assert loaded_n is not None
    assert loaded_n.files[0].data == b'{"type":"user"}\n'

    # Canonical-only overwrite succeeds atomically.
    canon_manifest = _build_manifest(session, None)
    j4 = FileTransactionJournal(tmp_path / "archives")
    store.write_bundle(str(out_a), canon_manifest, session, None, j4, overwrite=True)
    j4.commit()
    loaded_cm, loaded_cs, loaded_cn = store.read_bundle(str(out_a))
    assert loaded_cm.mode == "canonical"
    assert loaded_cs == session
    assert loaded_cn is None


def test_zip_bundle_store_rejects_tampered_sha256_missing_or_extra_entries(tmp_path: Path) -> None:
    store = ZipBundleArchiveStore(RehitchConfig())
    session = _sample_session()
    manifest = _build_manifest(session, None)
    bundle_path = tmp_path / "valid.rehitch"
    j = FileTransactionJournal(tmp_path / "archives")
    store.write_bundle(str(bundle_path), manifest, session, None, j)
    j.commit()

    # Tamper canonical.json content without updating manifest SHA-256.
    tampered = tmp_path / "tampered.rehitch"
    with zipfile.ZipFile(bundle_path, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == CANONICAL_ENTRY_NAME:
                data = data.replace(b"Fix bug", b"Fix BUG")
            zout.writestr(info.filename, data)
    with pytest.raises(CorruptSessionError, match="SHA-256 mismatch"):
        store.read_bundle(str(tampered))

    # Smuggle an extra unlisted entry into the archive.
    smuggled = tmp_path / "smuggled.rehitch"
    with zipfile.ZipFile(bundle_path, "r") as zin, zipfile.ZipFile(smuggled, "w") as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info.filename))
        zout.writestr("native/extra.txt", b"surprise")
    with pytest.raises(CorruptSessionError, match="disagree with manifest"):
        store.read_bundle(str(smuggled))


@pytest.mark.parametrize(("count", "size"), [(1, 8_192), (10_000, 0)], ids=["too large", "too many files"])
def test_export_never_writes_a_bundle_that_an_import_refuses(tmp_path: Path, count: int, size: int) -> None:
    session = _sample_session()
    package = _package_with_plan(session, "native/claude/plans/plan.md", "plan.md")
    data = b"x" * size
    extra = tuple(
        NativePayloadFile(arcname=f"native/claude/plans/{n}.md", role="artifact", sidecar_kind="plan", relpath=f"{n}.md", data=data)
        for n in range(count)
    )
    crowded = package.model_copy(update={"files": (*package.files, *extra)})
    path = tmp_path / "crowded.rehitch"
    journal = FileTransactionJournal(tmp_path)
    small = ZipBundleArchiveStore(RehitchConfig(max_source_bytes=4_096))
    with pytest.raises(RehitchError, match="--canonical-only"):
        small.write_bundle(str(path), _build_manifest(session, crowded), session, crowded, journal)
    assert not path.exists()
    small.write_bundle(str(path), _build_manifest(session, package), session, package, journal)
    assert small.read_manifest(str(path)).includes_native is True


def _write_travelled_bundle(tmp_path: Path) -> Path:
    session = _sample_session()
    package = _package_with_plan(session, "native/claude/plans/plan.md", "plan.md")
    path = tmp_path / "travelled.rehitch"
    ZipBundleArchiveStore().write_bundle(
        str(path), _build_manifest(session, package), session, package, FileTransactionJournal(tmp_path)
    )
    return path


def test_a_flipped_bit_is_refused_or_changes_nothing(tmp_path: Path) -> None:
    path, store = _write_travelled_bundle(tmp_path), ZipBundleArchiveStore()
    intact, expected = path.read_bytes(), store.read_bundle(str(path))
    refused, flips = 0, range(0, len(intact), 3)
    for at in flips:
        path.write_bytes(intact[:at] + bytes([intact[at] ^ 1 << at % 8]) + intact[at + 1 :])
        try:
            assert store.read_bundle(str(path)) == expected
        except CorruptSessionError:
            refused += 1
    assert refused > len(flips) / 2


@pytest.mark.parametrize(
    ("record", "offset"),
    [
        pytest.param(b"PK\x01\x02", 6, id="an entry that asks for a newer ZIP version"),
        pytest.param(b"PK\x05\x06", 19, id="a directory that starts elsewhere"),
    ],
)
def test_damage_in_the_archive_directory_is_refused(tmp_path: Path, record: bytes, offset: int) -> None:
    path = _write_travelled_bundle(tmp_path)
    raw = bytearray(path.read_bytes())
    raw[raw.index(record) + offset] |= 64
    path.write_bytes(raw)
    with pytest.raises(CorruptSessionError):
        ZipBundleArchiveStore().read_bundle(str(path))


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA, zipfile.ZIP_ZSTANDARD, "encrypted"])
def test_entry_packed_in_a_way_no_export_uses_is_refused_unread(tmp_path: Path, method: int | str) -> None:
    session = _sample_session()
    path = tmp_path / "odd.rehitch"
    packing = method if isinstance(method, int) else zipfile.ZIP_STORED
    with zipfile.ZipFile(path, "w", compression=packing) as zf:
        zf.writestr(MANIFEST_ENTRY_NAME, _build_manifest(session, None).model_dump_json())
        zf.writestr(CANONICAL_ENTRY_NAME, serialize_canonical_session(session))
    if method == "encrypted":
        raw = bytearray(path.read_bytes())
        raw[raw.index(b"PK\x01\x02") + 8] |= 1
        path.write_bytes(raw)
    for read in (ZipBundleArchiveStore().read_manifest, ZipBundleArchiveStore().read_bundle):
        with pytest.raises(CorruptSessionError, match="packed in a way"):
            read(str(path))


def test_a_flood_of_invalid_values_is_reported_in_one_line(tmp_path: Path) -> None:
    session = _sample_session()
    manifest = json.loads(_build_manifest(session, None).model_dump_json())
    path = tmp_path / "flood.rehitch"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(MANIFEST_ENTRY_NAME, json.dumps({**manifest, "entries": [0] * 5_000}))
    with pytest.raises(CorruptSessionError, match="Invalid bundle manifest: 5000 values") as refused:
        ZipBundleArchiveStore().read_manifest(str(path))
    assert len(str(refused.value)) < 200


def test_zip_bundle_store_refuses_zip_slip_traversal_symlinks_and_zip_bombs(tmp_path: Path) -> None:
    store = ZipBundleArchiveStore(RehitchConfig(max_source_bytes=2_048))

    # Zip-slip traversal entry.
    slip = tmp_path / "slip.rehitch"
    with zipfile.ZipFile(slip, "w") as zf:
        zf.writestr("../escape.txt", b"evil")
    with pytest.raises(CorruptSessionError, match="traversal"):
        store.read_manifest(str(slip))

    # Unix symlink entry inside zip.
    sym = tmp_path / "symlink_entry.rehitch"
    with zipfile.ZipFile(sym, "w") as zf:
        info = zipfile.ZipInfo("native/link.txt")
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        zf.writestr(info, b"/etc/passwd")
    with pytest.raises(CorruptSessionError, match="symlink"):
        store.read_manifest(str(sym))

    # Zip-bomb exceeding max_total_bytes (2 * 2048 = 4096 bytes).
    bomb = tmp_path / "bomb.rehitch"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST_ENTRY_NAME, b"{}")
        zf.writestr(CANONICAL_ENTRY_NAME, b"A" * 10_000)
    with pytest.raises(CorruptSessionError, match="exceeds bound"):
        store.read_manifest(str(bomb))


@settings(derandomize=True, database=None, max_examples=90)
@given(
    bad_name=st.one_of(
        st.text(min_size=1, max_size=16).map(lambda s: f"../{s}"),
        st.text(min_size=1, max_size=16).map(lambda s: f"/{s}"),
        st.text(min_size=1, max_size=16).map(lambda s: f"C:/{s}"),
        st.text(min_size=1, max_size=16).map(lambda s: f"native\\{s}"),
        st.text(min_size=1, max_size=16).map(lambda s: f"native/sub/../{s}"),
        st.text(min_size=1, max_size=16).map(lambda s: f"native/ok\x00{s}"),
        st.tuples(st.text(max_size=8), st.text(max_size=8)).map(lambda p: f"{p[0]}:{p[1]}/ok"),
        st.tuples(st.text(max_size=8), st.text(max_size=8)).map(lambda p: f"native/{p[0]}:{p[1]}/ok"),
        st.tuples(st.text(max_size=8), st.text(max_size=8)).map(lambda p: f"native/ok/{p[0]}:{p[1]}"),
    )
)
def test_property_zip_bundle_store_rejects_any_unsafe_arcname(bad_name: str) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("placeholder")
        info.filename = bad_name
        zf.writestr(info, b"payload")
    from rehitch.adapters.bundles.zip_store import _validate_archive_structure

    with zipfile.ZipFile(io.BytesIO(buf.getvalue()), "r") as zf:
        with pytest.raises(CorruptSessionError):
            _validate_archive_structure(zf, max_total_bytes=1_000_000)
