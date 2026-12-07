import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import cast

from rehitch.domain.interfaces import ICatalogStore
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import SessionDescriptor

_DDL = """
CREATE TABLE IF NOT EXISTS sessions (
    harness TEXT NOT NULL,
    session_id TEXT NOT NULL,
    source_path TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    byte_size INTEGER NOT NULL,
    cwd TEXT,
    title TEXT,
    primary_model TEXT,
    started_at TEXT,
    updated_at TEXT,
    is_subagent INTEGER NOT NULL DEFAULT 0,
    parent_session_id TEXT,
    PRIMARY KEY (harness, session_id)
);
CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(updated_at DESC);
"""


def _file_signature(descriptor: SessionDescriptor) -> tuple[int, int]:
    raw_path = descriptor.source_path.split("#", 1)[0]
    p = Path(raw_path)
    try:
        st = p.stat()
        return int(st.st_mtime_ns), int(st.st_size)
    except OSError:
        return 0, descriptor.byte_size


def _escape_like(token: str) -> str:
    return token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SqliteCatalogStore(ICatalogStore):

    """

    Incremental SQLite session metadata index storing zero message bodies.


    Usage
    -----
    Point at a local SQLite path and call `upsert_descriptors` followed by
    `search` to query metadata without reading full session transcripts.
    ```python
    from pathlib import Path
    from rehitch.adapters.catalog import SqliteCatalogStore

    store = SqliteCatalogStore(Path("catalog.db"))
    matches = store.search(query="auth", harness="claude")
    ```

    """

    def __init__(self, db_path: Path) -> None:

        """

        Bind the catalog store to its target SQLite file path.


        Parameters
        ----------
        db_path : Path
            Filesystem location for `<rehitch_data_dir>/catalog.db`.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._db_path), timeout=5)
        conn.executescript(_DDL)
        return conn

    def upsert_descriptors(self, descriptors: Sequence[SessionDescriptor]) -> int:

        """

        Incrementally insert or update descriptors whose `(mtime_ns, byte_size)` changed.


        Parameters
        ----------
        descriptors : Sequence[SessionDescriptor]
            Lightweight session descriptors scanned from local harness stores.


        Returns
        -------
        changed : int
            Count of inserted or updated session rows in the catalog.


        Raises
        ------
        None.

        """

        changed = 0
        with closing(self._connect()) as conn:
            for desc in descriptors:
                mtime_ns, byte_size = _file_signature(desc)
                existing = conn.execute(
                    "SELECT mtime_ns, byte_size, source_path, title FROM sessions WHERE harness = ? AND session_id = ?",
                    (desc.harness, desc.session_id),
                ).fetchone()
                if existing and (
                    existing[0],
                    existing[1],
                    existing[2],
                    existing[3],
                ) == (mtime_ns, byte_size, desc.source_path, desc.title):
                    continue
                conn.execute(
                    """
                    INSERT OR REPLACE INTO sessions (
                        harness, session_id, source_path, mtime_ns, byte_size,
                        cwd, title, primary_model, started_at, updated_at,
                        is_subagent, parent_session_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        desc.harness,
                        desc.session_id,
                        desc.source_path,
                        mtime_ns,
                        byte_size,
                        desc.cwd,
                        desc.title,
                        desc.primary_model,
                        desc.started_at,
                        desc.updated_at,
                        1 if desc.is_subagent else 0,
                        desc.parent_session_id,
                    ),
                )
                changed += 1
            conn.commit()
        return changed

    def search(
        self,
        query: str | None,
        harness: HarnessId | None,
        cwd: str | None,
        include_paths: bool,
        limit: int,
    ) -> list[SessionDescriptor]:

        """

        Query indexed metadata rows using unordered whitespace tokens and optional filters.


        Parameters
        ----------
        query : str | None
            Whitespace-tokenized query matching titles, IDs, and optionally workspace paths.
        harness : HarnessId | None
            Optional source harness restriction.
        cwd : str | None
            Optional exact working-directory filter.
        include_paths : bool
            Whether `query` tokens also match `cwd` and `source_path` columns.
        limit : int
            Maximum number of descriptors returned.


        Returns
        -------
        results : list[SessionDescriptor]
            Matching descriptors ordered by `updated_at` descending.


        Raises
        ------
        None.

        """

        clauses: list[str] = []
        params: list[object] = []
        if harness is not None:
            clauses.append("harness = ?")
            params.append(harness)
        if cwd is not None:
            clauses.append("cwd = ?")
            params.append(cwd)

        if query:
            tokens = [tok.lower() for tok in query.split() if tok.strip()]
            haystack = (
                "LOWER(COALESCE(title, '') || ' ' || session_id || ' ' || COALESCE(cwd, '') || ' ' || source_path)"
                if include_paths
                else "LOWER(COALESCE(title, '') || ' ' || session_id)"
            )
            for token in tokens:
                clauses.append(f"{haystack} LIKE ? ESCAPE '\\'")
                params.append(f"%{_escape_like(token)}%")

        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        select_head = (
            "SELECT harness, session_id, source_path, byte_size, cwd, title, "
            "primary_model, started_at, updated_at, is_subagent, parent_session_id "
            "FROM sessions"
        )
        order_tail = " ORDER BY COALESCE(updated_at, '') DESC, session_id ASC LIMIT ?"
        sql = select_head + where_sql + order_tail
        params.append(max(1, limit))

        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()

        return [
            SessionDescriptor(
                harness=cast(HarnessId, row[0]),
                session_id=str(row[1]),
                source_path=str(row[2]),
                byte_size=int(row[3]),
                cwd=str(row[4]) if row[4] is not None else None,
                title=str(row[5]) if row[5] is not None else None,
                primary_model=str(row[6]) if row[6] is not None else None,
                started_at=str(row[7]) if row[7] is not None else None,
                updated_at=str(row[8]) if row[8] is not None else None,
                is_subagent=bool(row[9]),
                parent_session_id=str(row[10]) if row[10] is not None else None,
            )
            for row in rows
        ]
