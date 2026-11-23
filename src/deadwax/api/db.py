"""The collection database: Postgres in production, SQLite for a single user on one
machine (and for the fast test suite).

One small layer so the rest of the code writes SQL once:
- `?` placeholders everywhere (translated to `%s` for psycopg);
- rows that work both as `row["col"]` and `row[0]`, and with `dict(row)`;
- `with db.connect() as con:` is one transaction, committed on success;
- DDL uses `{FLOAT}` / `{SERIAL_PK}` for the few types that differ (Postgres REAL is
  4-byte: far too coarse for Unix timestamps).

URLs: `postgresql://user:pass@host/db` or `sqlite:///path/to/file.sqlite`.
Postgres connections come from a small pool, shared across threads.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, ClassVar

DIALECT_TYPES = {
    "sqlite": {"FLOAT": "REAL", "SERIAL_PK": "INTEGER PRIMARY KEY"},
    "postgres": {"FLOAT": "DOUBLE PRECISION", "SERIAL_PK": "BIGSERIAL PRIMARY KEY"},
}


class Row(dict):
    """A dict row that also answers to column positions, like sqlite3.Row."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)

    def __iter__(self):  # type: ignore[override]  # tuple-like unpacking: a, b = row
        return iter(self.values())


class Cursor:
    def __init__(self, rows: list[Row] | None, rowcount: int):
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchone(self) -> Row | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[Row]:
        return self._rows

    def scalar(self) -> Any:
        """First column of the first row (None if there's no row)."""
        return self._rows[0][0] if self._rows else None

    def __iter__(self) -> Iterator[Row]:
        return iter(self._rows)


class Conn:
    def __init__(self, raw: Any, kind: str):
        self.raw = raw
        self.kind = kind

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Cursor:
        if self.kind == "postgres":
            sql = sql.replace("%", "%%").replace("?", "%s")
            cur = self.raw.execute(sql, tuple(params))
            rows = None
            if cur.description is not None:
                names = [d.name for d in cur.description]
                rows = [Row(zip(names, r)) for r in cur.fetchall()]
            return Cursor(rows, cur.rowcount)
        cur = self.raw.execute(sql, tuple(params))
        rows = None
        if cur.description is not None:
            names = [d[0] for d in cur.description]
            rows = [Row(zip(names, r)) for r in cur.fetchall()]
        return Cursor(rows, cur.rowcount)

    def script(self, ddl: str) -> None:
        """Run several `;`-separated statements (no `;` inside string literals)."""
        for name, sql_type in DIALECT_TYPES[self.kind].items():
            ddl = ddl.replace("{" + name + "}", sql_type)  # not str.format: comments have braces
        ddl = re.sub(r"--[^\n]*", "", ddl)  # comments may contain ";"
        for stmt in ddl.split(";"):
            if stmt.strip() and not _only_comments(stmt):
                self.execute(stmt)

    def columns(self, table: str) -> set[str]:
        if self.kind == "postgres":
            return {
                r[0]
                for r in self.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = ?",
                    (table,),
                )
            }
        return {r["name"] for r in self.execute(f"PRAGMA table_info({table})")}

    def type(self, name: str) -> str:
        """FLOAT / SERIAL_PK in this dialect (for ALTER TABLE ADD COLUMN)."""
        return DIALECT_TYPES[self.kind].get(name, name)


def _only_comments(stmt: str) -> bool:
    return all(not line.strip() or line.strip().startswith("--") for line in stmt.splitlines())


class Database:
    _open: ClassVar[list[Database]] = []  # Postgres pools, so tests can close them all

    def __init__(self, url: str):
        self.url = url
        if url.startswith(("postgresql://", "postgres://")):
            self.kind = "postgres"
            from psycopg_pool import ConnectionPool

            self.pool = ConnectionPool(url, min_size=1, max_size=10, open=True)
            Database._open.append(self)
        elif url.startswith("sqlite:///"):
            self.kind = "sqlite"
            self.path = Path(url.removeprefix("sqlite:///"))
            self.path.parent.mkdir(parents=True, exist_ok=True)
        else:
            raise ValueError(f"unsupported database URL: {_redact(url)}")

    @classmethod
    def sqlite(cls, path: Path) -> Database:
        return cls(f"sqlite:///{path}")

    @contextmanager
    def connect(self) -> Iterator[Conn]:
        """One transaction: committed when the block ends, rolled back on error."""
        if self.kind == "postgres":
            with self.pool.connection() as raw:  # commits / rolls back on exit
                yield Conn(raw, "postgres")
            return
        lite = sqlite3.connect(self.path, timeout=30)
        try:
            lite.execute("PRAGMA foreign_keys=ON")
            lite.execute("PRAGMA journal_mode=WAL")
            with lite:  # commits / rolls back
                yield Conn(lite, "sqlite")
        finally:
            lite.close()

    def close(self) -> None:
        if self.kind == "postgres":
            self.pool.close()
            if self in Database._open:
                Database._open.remove(self)

    @classmethod
    def close_all(cls) -> None:
        for db in list(cls._open):
            db.close()

    def __repr__(self) -> str:
        return f"Database({_redact(self.url)})"


def _redact(url: str) -> str:
    """Never print a password."""
    return re.sub(r"//([^:/@]+):[^@]*@", r"//\1:***@", url)
