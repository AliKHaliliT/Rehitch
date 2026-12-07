import sqlite3
from contextlib import closing
from pathlib import Path

from rehitch.adapters.catalog import SqliteCatalogStore
from rehitch.domain.interfaces import ICatalogStore
from rehitch.domain.schemas.sessions import SessionDescriptor


def test_sqlite_catalog_incremental_upsert_and_multi_token_search(tmp_path: Path) -> None:
    src1 = tmp_path / "sessions" / "s1.jsonl"
    src2 = tmp_path / "sessions" / "s2.jsonl"
    src1.parent.mkdir(parents=True)
    src1.write_text('{"id":"s1"}\n', encoding="utf-8")
    src2.write_text('{"id":"s2"}\n', encoding="utf-8")

    store = SqliteCatalogStore(tmp_path / "data" / "catalog.db")
    assert isinstance(store, ICatalogStore)

    d1 = SessionDescriptor(
        session_id="11111111-1111-4111-8111-111111111111",
        harness="claude",
        source_path=str(src1),
        cwd="/workspace/alpha-repo",
        title="Auth Lock Ordering Fix",
        primary_model="claude-opus-4-5",
        updated_at="2026-12-07T10:00:00Z",
        byte_size=src1.stat().st_size,
    )
    d2 = SessionDescriptor(
        session_id="ses_22222222222242228222",
        harness="opencode",
        source_path=str(src2),
        cwd="/workspace/beta-billing",
        title="Invoice Migration Helper",
        primary_model="opencode-sonnet",
        updated_at="2026-12-07T09:00:00Z",
        byte_size=src2.stat().st_size,
    )

    assert store.upsert_descriptors([d1, d2]) == 2
    assert store.upsert_descriptors([d1, d2]) == 0

    src1.write_text('{"id":"s1","extra":1}\n', encoding="utf-8")
    assert store.upsert_descriptors([d1, d2]) == 1

    # Unordered case-insensitive token matching.
    hits = store.search(query="ordering AUTH", harness=None, cwd=None, include_paths=False, limit=10)
    assert [h.session_id for h in hits] == [d1.session_id]

    # CWD tokens match only when include_paths=True.
    assert store.search(query="beta-billing", harness=None, cwd=None, include_paths=False, limit=10) == []
    path_hits = store.search(query="beta-billing", harness="opencode", cwd=None, include_paths=True, limit=10)
    assert [h.session_id for h in path_hits] == [d2.session_id]

    # Confirm catalog stores zero message body columns.
    with closing(sqlite3.connect(str(tmp_path / "data" / "catalog.db"))) as conn:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info('sessions')").fetchall()}
    assert not (cols & {"messages", "events", "body", "text"})
