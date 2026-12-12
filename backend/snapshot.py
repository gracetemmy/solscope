"""Hosted-snapshot packaging: a large base file that rarely changes plus a small file of changes since it.

The site is republished often, and Vercel only uploads files whose content changed, so splitting the export keeps each
refresh small. `restore` rebuilds exactly the exported database; `make_delta` + `differences` let the publisher prove it.
"""
from __future__ import annotations

import gzip
import os
import shutil
import sqlite3
from pathlib import Path


def gunzip(src: Path, dst: Path) -> None:
    part = dst.with_name(f"{dst.name}.{os.getpid()}.part")
    with gzip.open(src, "rb") as a, open(part, "wb") as b:
        shutil.copyfileobj(a, b, 1 << 20)
    part.replace(dst)


def gzip_file(src: Path, dst: Path) -> None:
    with open(src, "rb") as a, open(dst, "wb") as raw, gzip.GzipFile("", "wb", 6, raw, mtime=0) as b:
        shutil.copyfileobj(a, b, 1 << 20)


def _tables(con: sqlite3.Connection, schema: str) -> dict[str, str | None]:
    """table -> its integer primary key column (None: no single integer key, so the table is replaced whole)."""
    out = {}
    for (t,) in con.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        pk = [c for c in con.execute(f"PRAGMA {schema}.table_info('{t}')").fetchall() if c[5]]
        out[t] = pk[0][1] if len(pk) == 1 and pk[0][2].upper() == "INTEGER" else None
    return out


def _schema(con: sqlite3.Connection, schema: str) -> list:
    return sorted(r[0] for r in con.execute(f"SELECT sql FROM {schema}.sqlite_master WHERE sql IS NOT NULL").fetchall())


def make_delta(base: Path, current: Path, delta: Path) -> bool:
    """Write the rows that differ between base and current. False if the table structure changed (needs a new base)."""
    delta.unlink(missing_ok=True)
    con = sqlite3.connect(delta)
    try:
        con.execute("ATTACH ? AS b", (str(base),))
        con.execute("ATTACH ? AS c", (str(current),))
        if _schema(con, "b") != _schema(con, "c"):
            return False
        con.execute("CREATE TABLE main._deleted (tbl TEXT, id INTEGER)")
        con.execute("CREATE TABLE main._replaced (tbl TEXT)")
        for t, pk in _tables(con, "c").items():
            if pk is None:
                con.execute(f'CREATE TABLE main."{t}" AS SELECT * FROM c."{t}"')
                con.execute("INSERT INTO _replaced VALUES (?)", (t,))
                continue
            con.execute(f'CREATE TABLE main."{t}" AS SELECT * FROM c."{t}" EXCEPT SELECT * FROM b."{t}"')
            con.execute(f'INSERT INTO _deleted SELECT ?, "{pk}" FROM b."{t}" WHERE "{pk}" NOT IN (SELECT "{pk}" FROM c."{t}")', (t,))
        con.commit()
        return True
    finally:
        con.close()


def apply_delta(db: Path, delta: Path) -> None:
    con = sqlite3.connect(db)
    try:
        con.execute("PRAGMA synchronous=OFF")
        con.execute("ATTACH ? AS d", (str(delta),))
        replaced = {t for t, in con.execute("SELECT tbl FROM d._replaced")}
        tables = _tables(con, "main")
        for t, pk in tables.items():  # every removal first: a re-used unique value must not collide
            if t in replaced:
                con.execute(f'DELETE FROM main."{t}"')
            else:
                con.execute(f'DELETE FROM main."{t}" WHERE "{pk}" IN (SELECT id FROM d._deleted WHERE tbl = ?) '
                            f'OR "{pk}" IN (SELECT "{pk}" FROM d."{t}")', (t,))
        for t in tables:
            con.execute(f'INSERT INTO main."{t}" SELECT * FROM d."{t}"')
        con.commit()
    finally:
        con.close()


def differences(a: Path, b: Path) -> dict[str, int]:
    """Rows present in only one of two databases, per table (empty dict: identical contents)."""
    con = sqlite3.connect(a)
    try:
        con.execute("ATTACH ? AS o", (str(b),))
        out = {}
        for t in _tables(con, "main"):
            n = sum(con.execute(f'SELECT COUNT(*) FROM (SELECT * FROM {x}."{t}" EXCEPT SELECT * FROM {y}."{t}")').fetchone()[0]
                    for x, y in (("main", "o"), ("o", "main")))
            if n:
                out[t] = n
        return out
    finally:
        con.close()


def restore(base_gz: Path, delta_gz: Path, dst: Path) -> None:
    """Rebuild the exported database at dst. Atomic: a half-built file is never opened."""
    work = dst.with_name(f"{dst.name}.{os.getpid()}.work")
    changes = dst.with_name(f"{dst.name}.{os.getpid()}.delta")
    gunzip(base_gz, work)
    if delta_gz.exists():
        gunzip(delta_gz, changes)
        apply_delta(work, changes)
        changes.unlink()
    work.replace(dst)
