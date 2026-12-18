"""Database-backed execution locks shared by all server processes.

A lock is a row in the execution_locks table. One process owns it until the
lease expires or the owner releases it. The insert/update is a single atomic
statement, so two processes cannot both become the owner at the same time.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.database.db import to_naive_utc

_ACQUIRE_SQL = text(
    "INSERT INTO execution_locks (name, owner, acquired_at, expires_at) "
    "VALUES (:name, :owner, :now, :expires) "
    "ON CONFLICT (name) DO UPDATE SET owner = :owner, acquired_at = :now, expires_at = :expires "
    "WHERE execution_locks.expires_at <= :now OR execution_locks.owner = :owner"
)
_SELECT_OWNER_SQL = text("SELECT owner FROM execution_locks WHERE name = :name")
_RELEASE_SQL = text("DELETE FROM execution_locks WHERE name = :name AND owner = :owner")


def _is_memory_sqlite(engine) -> bool:
    return str(engine.url) in ("sqlite://", "sqlite:///:memory:")


def acquire_db_lock(engine, name: str, owner: str, ttl_seconds: float,
                    now: datetime, wait_seconds: float = 0.0) -> bool:
    """Try to take the named lock. Returns True only for the owner.

    If wait_seconds is above zero, retry until the lock is free or the wait
    ends. Memory SQLite shares one connection, so it relies on the in-process
    lock and always reports success here.
    """
    if _is_memory_sqlite(engine):
        return True
    now_naive = to_naive_utc(now)
    expires = now_naive + timedelta(seconds=max(1.0, float(ttl_seconds)))
    deadline = time.monotonic() + max(0.0, float(wait_seconds))
    while True:
        try:
            with engine.begin() as conn:
                conn.execute(_ACQUIRE_SQL, {
                    "name": name, "owner": owner, "now": now_naive, "expires": expires,
                })
                row = conn.execute(_SELECT_OWNER_SQL, {"name": name}).first()
            if row is not None and row[0] == owner:
                return True
        except OperationalError:
            # Another process holds the SQLite write lock; retry until the deadline.
            if time.monotonic() >= deadline:
                return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def release_db_lock(engine, name: str, owner: str) -> None:
    if _is_memory_sqlite(engine):
        return
    try:
        with engine.begin() as conn:
            conn.execute(_RELEASE_SQL, {"name": name, "owner": owner})
    except OperationalError:
        # The lease expires on its own; a failed release must not hide the result.
        pass


def lock_owner(engine, name: str) -> Optional[str]:
    if _is_memory_sqlite(engine):
        return None
    try:
        with engine.connect() as conn:
            row = conn.execute(_SELECT_OWNER_SQL, {"name": name}).first()
        return str(row[0]) if row is not None else None
    except OperationalError:
        return None


__all__ = ["acquire_db_lock", "release_db_lock", "lock_owner"]
