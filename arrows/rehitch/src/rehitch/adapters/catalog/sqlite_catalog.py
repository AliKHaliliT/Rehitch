import os
import sqlite3
from collections.abc import Collection, Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from rehitch.adapters.filesystem import paths_match
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ICatalogStore
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import SessionDescriptor
from rehitch.domain.schemas.text import replace_lone_surrogates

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
        mtime_ns = int(st.st_mtime_ns)
        byte_size = int(st.st_size)
    except OSError:
        return 0, descriptor.byte_size
    wal = Path(f"{raw_path}-wal")
    try:
        if wal.exists() and not wal.is_symlink():
            wst = wal.stat()
            mtime_ns = max(mtime_ns, int(wst.st_mtime_ns))
            byte_size += int(wst.st_size)
    except OSError:
        pass
    return mtime_ns, byte_size


def _parse_iso_epoch(ts: str | None) -> float:
    if not ts or not ts.strip():
        return -1.0
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return -1.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).timestamp()


def _matches_tokens(
    desc: SessionDescriptor,
    tokens: list[str],
    include_paths: bool,
) -> bool:
    if not tokens:
        return True
    parts = [desc.title or "", desc.session_id]
    if include_paths:
        parts.extend([desc.cwd or "", desc.source_path])
    haystack = " ".join(parts).casefold()
    return all(tok in haystack for tok in tokens)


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
    matches = store.search(query="auth", harness="claude", cwd=None, include_paths=False, limit=25)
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

    def _connect_rw(self) -> sqlite3.Connection:
        if self._db_path.is_symlink():
            raise CorruptSessionError(f"Refusing to open symlinked catalog database: {self._db_path}")
        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            existed = self._db_path.exists()
            conn = sqlite3.connect(str(self._db_path), timeout=5)
            if not existed and os.name != "nt":
                os.chmod(self._db_path, 0o600)
            conn.executescript(_DDL)
            return conn
        except (OSError, sqlite3.Error) as exc:
            raise CorruptSessionError(f"Failed to open catalog database {self._db_path}: {exc}") from exc

    def _connect_ro(self) -> sqlite3.Connection | None:
        if self._db_path.is_symlink():
            raise CorruptSessionError(f"Refusing to read symlinked catalog database: {self._db_path}")
        if not self._db_path.is_file():
            return None
        uri = f"{self._db_path.resolve().as_uri()}?mode=ro"
        try:
            return sqlite3.connect(uri, uri=True, timeout=5)
        except (OSError, sqlite3.Error) as exc:
            raise CorruptSessionError(f"Failed to read catalog database {self._db_path}: {exc}") from exc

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
        CorruptSessionError
            When the catalog database is symlinked or unreadable.

        """

        changed = 0
        try:
            with closing(self._connect_rw()) as conn:
                for desc in descriptors:
                    mtime_ns, byte_size = _file_signature(desc)
                    source_path = replace_lone_surrogates(desc.source_path)
                    existing = conn.execute(
                        "SELECT mtime_ns, byte_size, source_path, title, updated_at, is_subagent "
                        "FROM sessions WHERE harness = ? AND session_id = ?",
                        (desc.harness, desc.session_id),
                    ).fetchone()
                    if existing and (
                        existing[0],
                        existing[1],
                        existing[2],
                        existing[3],
                        existing[4],
                        bool(existing[5]),
                    ) == (mtime_ns, byte_size, source_path, desc.title, desc.updated_at, desc.is_subagent):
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
                            source_path,
                            mtime_ns,
                            byte_size,
                            replace_lone_surrogates(desc.cwd) if desc.cwd else desc.cwd,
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
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Catalog database upsert failed: {exc}") from exc
        return changed

    def prune_missing(self, harness: HarnessId, live_ids: Collection[str]) -> int:

        """

        Delete indexed rows for `harness` whose `session_id` no longer exists on disk.


        Parameters
        ----------
        harness : HarnessId
            Harness whose stale catalog entries should be removed.
        live_ids : Collection[str]
            Current session identifiers discovered on disk for `harness`.


        Returns
        -------
        removed : int
            Count of pruned catalog rows.


        Raises
        ------
        CorruptSessionError
            When the catalog database is symlinked or unreadable.

        """

        live_set = set(live_ids)
        removed = 0
        try:
            with closing(self._connect_rw()) as conn:
                rows = conn.execute(
                    "SELECT session_id FROM sessions WHERE harness = ?",
                    (harness,),
                ).fetchall()
                stale = [str(r[0]) for r in rows if str(r[0]) not in live_set]
                for sid in stale:
                    conn.execute(
                        "DELETE FROM sessions WHERE harness = ? AND session_id = ?",
                        (harness, sid),
                    )
                    removed += 1
                conn.commit()
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Catalog prune failed: {exc}") from exc
        return removed

    def search(
        self,
        query: str | None,
        harness: HarnessId | None,
        cwd: str | None,
        include_paths: bool,
        limit: int,
        *,
        include_subagents: bool = False,
    ) -> list[SessionDescriptor]:

        """

        Query indexed metadata rows using unordered Unicode whitespace tokens and optional filters.


        Parameters
        ----------
        query : str | None
            Whitespace-tokenized query matching titles, IDs, and optionally workspace paths.
        harness : HarnessId | None
            Optional source harness restriction.
        cwd : str | None
            Optional working-directory filter matched with normalized path semantics.
        include_paths : bool
            Whether `query` tokens also match `cwd` and `source_path` columns.
        limit : int
            Maximum number of descriptors returned.
        include_subagents : bool
            Whether delegated subagent rows should be included in search results.


        Returns
        -------
        results : list[SessionDescriptor]
            Matching descriptors ordered by `updated_at` descending.


        Raises
        ------
        CorruptSessionError
            When the catalog database is symlinked or corrupt.

        """

        conn = self._connect_ro()
        if conn is None:
            return []

        clauses: list[str] = []
        params: list[object] = []
        if not include_subagents:
            clauses.append("is_subagent = 0")
        if harness is not None:
            clauses.append("harness = ?")
            params.append(harness)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT harness, session_id, source_path, byte_size, cwd, title, "
            "primary_model, started_at, updated_at, is_subagent, parent_session_id "
            "FROM sessions" + where_sql
        )
        try:
            with closing(conn) as active_conn:
                rows = active_conn.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Catalog search failed: {exc}") from exc

        tokens = [tok.casefold() for tok in (query or "").split() if tok.strip()]
        matches: list[SessionDescriptor] = []
        for row in rows:
            desc = SessionDescriptor(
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
            if cwd is not None and not paths_match(desc.cwd, cwd):
                continue
            if not _matches_tokens(desc, tokens, include_paths):
                continue
            matches.append(desc)

        matches.sort(key=lambda d: (-_parse_iso_epoch(d.updated_at), d.session_id))
        return matches[: max(1, limit)]
