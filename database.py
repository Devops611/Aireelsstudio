"""Small DB-API bridge for SQLite development and PostgreSQL deployments.

All write decisions use ``BEGIN IMMEDIATE``. On PostgreSQL this acquires one
transaction-scoped advisory lock. Rendering never holds that lock; it serializes
only short control-plane mutations. This intentionally favours correctness over
very-high-throughput queue claims. Connections always close on context exit.
"""
import os
import re
import sqlite3
from pathlib import Path

CONTROL_LOCK = 719190001


def state_root():
    return Path(os.getenv("STUDIO_STATE", str(Path(__file__).parent / "state"))).resolve()


def backend():
    value = os.getenv("DATABASE_URL", "")
    if value and not value.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_URL must be a PostgreSQL URL; omit it for SQLite")
    return "postgres" if value else "sqlite"


def _postgres_sql(sql):
    # Our statements are static SQL; parameters are NEVER interpolated. Skip
    # quoted literals/identifiers while replacing DB-API qmark placeholders.
    parts = re.split(r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\")", sql)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r"\bBLOB\b", "BYTEA", parts[i], flags=re.I)
        parts[i] = re.sub(r"\bINTEGER\b", "BIGINT", parts[i], flags=re.I)
        parts[i] = parts[i].replace("?", "%s")
    return "".join(parts)


class Connection:
    def __init__(self, raw, dialect):
        self.raw, self.dialect = raw, dialect
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, kind, value, tb):
        try:
            self.raw.rollback() if kind else self.raw.commit()
        finally:
            self.close()

    def execute(self, sql, parameters=()):
        if self.dialect == "postgres":
            if sql.strip().upper() == "BEGIN IMMEDIATE":
                return self.raw.execute("SELECT pg_advisory_xact_lock(%s)", (CONTROL_LOCK,))
            sql = _postgres_sql(sql)
        return self.raw.execute(sql, parameters)

    def executemany(self, sql, parameters):
        if self.dialect == "postgres":
            cur = self.raw.cursor()
            cur.executemany(_postgres_sql(sql), parameters)
            return cur
        return self.raw.executemany(sql, parameters)

    def executescript(self, sql):
        # Only schema DDL without embedded semicolons is passed here. Unlike
        # sqlite3.executescript, do not silently commit an existing transaction.
        for statement in sql.split(";"):
            if statement.strip():
                self.execute(statement)

    def commit(self):
        return self.raw.commit()

    def rollback(self):
        return self.raw.rollback()

    def close(self):
        if not self.closed:
            self.raw.close()
            self.closed = True


def connect(path=None):
    if backend() == "postgres":
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("Install requirements-cloud.txt for PostgreSQL") from exc
        raw = psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10)
        return Connection(raw, "postgres")
    path = Path(path) if path else state_root() / "accounts.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    raw = sqlite3.connect(path, timeout=30)
    raw.execute("PRAGMA foreign_keys=ON")
    raw.execute("PRAGMA busy_timeout=30000")
    return Connection(raw, "sqlite")


def configure(db=connect):
    with db() as c:
        if c.dialect == "sqlite":
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=FULL")


def is_integrity_error(error):
    if isinstance(error, sqlite3.IntegrityError):
        return True
    return error.__class__.__module__.startswith("psycopg") and error.__class__.__name__ in {
        "UniqueViolation", "ForeignKeyViolation", "CheckViolation", "NotNullViolation"
    }
