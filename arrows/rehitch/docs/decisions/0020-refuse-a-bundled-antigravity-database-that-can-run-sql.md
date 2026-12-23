# 0020. Refuse a bundled Antigravity database that can run SQL

Status: Accepted
Date: 2026-12-23

## Context

A hybrid Antigravity bundle carries the conversation's SQLite database itself. The import changed a few rows of it in place and installed the rest as it came, its schema included. A schema is SQL text, and SQLite runs parts of that text when the file is opened, read, or written. Whoever wrote the bundle could therefore run SQL during the import, in every later `rehitch list`, and in Antigravity.

The adversary is the one of [0017. Refuse unsafe IDs, names, and network paths from a bundle](0017-refuse-unsafe-ids-names-and-network-paths-from-a-bundle.md), who sets every byte of the archive and its digests. With SQLite's built-in functions, SQL in a schema cannot leave its own database. It can hang a program, exhaust its memory, or show one content to a check and another to a later reader.

## Evidence

Bundles forged from a valid export, with the digest recomputed, were imported on Windows at `3362dd9` into throwaway stores. The last five rows need no view, trigger, virtual table, or generated column.

| What the bundled database held | What came of it |
| --- | --- |
| A view named `steps`, or a trigger on `trajectory_meta`, over an endless recursive query | The import did not return. |
| A view named `steps` that picks one of two tables by the clock | The import verified one text, and a later read returned another. |
| A view named `trajectory_metadata_blob` that turns endless later | Every later `rehitch list` hung, whatever the harness. |
| The same view, turning the workspace into a network path later | The next export passed that path to a filesystem call. |
| A view returning 30 random blobs of 100 MB | A bundle of 11 KB took 3.4 GB of memory. |
| 40 function calls in a `CHECK`, or 20 in an index expression | Bundles of 11 KB took 5.4 GB and 11.5 GB. |
| A `CHECK` that only chains `\|\|` over a long literal default | A bundle of 38 KB took 15.3 GB. |
| 300,000 `CREATE TABLE` statements, 2.8 MB as a bundle | The import took 69 s, and every later `rehitch list` 29 s. |
| A `trajectory_meta` that shares a page with the schema and whose column defaults spell a schema row | The database held no view before the import. The import's own `INSERT` then wrote a view named `steps` into it. |
| An index on `steps` whose entries differ from the table | The import read and verified the text in the index, while the table held another. |

The four switches of `Connection.setconfig` that bear on a hostile schema were tried one at a time, with the same result on SQLite 3.46.1, 3.53.4, and 3.55.0.

| Switch | What it does to a hostile schema |
| --- | --- |
| `SQLITE_DBCONFIG_ENABLE_VIEW` off | Reading a view fails, also through a virtual table that draws on one. |
| `SQLITE_DBCONFIG_ENABLE_TRIGGER` off | Triggers are skipped without an error. A `SELECT` fires none in any case. |
| `SQLITE_DBCONFIG_TRUSTED_SCHEMA` off | Functions that the application registers are refused, and Rehitch registers none. |
| `SQLITE_DBCONFIG_DEFENSIVE` on | Only statements that the application itself sends are restricted. |

None of them reaches a generated column, a `CHECK`, a computed `DEFAULT`, an index expression, or a virtual table.

Three results shaped the check itself.

- Loading a schema already evaluated a generated column of `sqlite_stat1`, so a check can be attacked before it has read anything.
- SQLite accepted an index on `sqlite_master` from a crafted file and answered a query for the schema from it, with a view left out.
- SQLite refused a second table of the same name, a table called `sqlite_master`, a row whose type contradicts its text, and text that does not parse. It accepted a row type of `VIEW` and the text `create/* x */virtual table`.

## Options considered

- Switch the four features off and import the rest. Rejected because of the second table, and because Antigravity would still run what was installed.
- Recognize active parts by the type column of the schema or by searching its text for keywords. Rejected because of the spellings SQLite accepts, which a search gets right only by repeating SQLite's own tokenizer.
- Refuse every `CHECK`, computed `DEFAULT`, and partial index. Rejected because a newer Antigravity may use a simple one, and one operation per row costs next to nothing.
- Copy the rows into a new database that has Rehitch's own schema. Rejected because tables and columns that a newer Antigravity adds would be lost without a word.
- Read the schema again after the import's own writes. Rejected because a shared page can also wait for a write by Antigravity.

## Decision

1. An import refuses a bundled database that is more than sound, plain tables and indexes, before it changes the database or writes a file. `CorruptSessionError` quotes what was found and names `--mode canonical`, which never opens the database.
2. SQLite is the judge. The schema is loaded on a connection that allows no function arguments, an expression depth of 2, statements of 10,000 characters, and 10,000 instructions per query. What still loads is one operation on stored values, so `DEFAULT -1`, `CHECK (note <> 'x')`, and `WHERE note IS NOT NULL` travel, while a function call with an argument or a nested expression does not. A schema of 1,427 statements fits, and the one Rehitch writes for Antigravity has nine.
3. Every statement has to begin with `CREATE TABLE`, `CREATE INDEX`, or `CREATE UNIQUE INDEX`, words that SQLite writes itself. That leaves out views, triggers, and virtual tables. `PRAGMA table_xinfo` finds a generated column.
4. `PRAGMA integrity_check` has to answer `ok`, which rules out shared pages and indexes that differ from their tables. `PRAGMA quick_check` does not compare the two and saves little, 0.80 s against 0.89 s for a database of 393 MB.
5. An export puts the user's own database through the same check. When it fails, the bundle carries the neutral copy alone and the reason is logged, so no export yields a bundle whose import is refused.
6. Every snapshot of an Antigravity database that Rehitch reads is opened with views off. The other three switches stay as they are, because they change nothing here.
7. The steps of a session are counted and measured against the configured limits while they are read. A column default is stored once and returned for many rows, so the size of the file does not bound them.
8. `conversation_summaries.db` keeps its triggers and views when Rehitch writes a row. The user owns that database, no bundle reaches its schema, and a trigger there may keep a search index in step.

## Consequences

The check takes 2 ms for an ordinary bundle. A session whose own database holds a view, a trigger, or a virtual table moves as a rebuilt session and loses what only the native files carry. If a release of Antigravity puts one into every conversation, no Antigravity bundle carries native files until this decision is revisited. If it turns a table that Rehitch reads into a view, Rehitch stops reading that table.

This does not cover:

- A database that reached the store in another way, by hand or through an import by an earlier version. Its views are off, but a generated column or a virtual table in it still runs when Rehitch reads it.
- The rows. Their text, paths, and sizes are the author's, apart from the values an import writes.
- The time a large file takes. The worst plain database that was found kept the check busy for 1.1 s per megabyte.
- A dry run, which never opens the database and so announces no refusal.
- A SQLite that was built without a limit on expression depth, where a chain of operators still loads.
