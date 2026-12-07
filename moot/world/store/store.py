"""SQLite world store combining world, account, and messaging persistence."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from moot.world.store.accounts import AccountStoreMixin
from moot.world.store.messages import MessageStoreMixin
from moot.world.store.schema import (
    _MIGRATIONS,
    _SCHEMA,
    OLDEST_SCHEMA,
    SCHEMA_VERSION,
    StoreError,
)
from moot.world.store.world import WorldStoreMixin


class Store(WorldStoreMixin, AccountStoreMixin, MessageStoreMixin):
    """SQLite persistence store for a world (file-backed or ``":memory:"``)."""

    def __init__(
        self, path: str | os.PathLike, clock: Callable[[], float] = time.time, *, migrate: bool = True
    ):
        self.path = path
        self.clock = clock  # clock used for timestamps (e.g. verb_history.saved_at)
        self.migrate = migrate  # automatically migrate older schemas on open when True
        # isolation_level=None disables sqlite3's implicit transactions so transaction()
        # controls exact boundaries; check_same_thread=False allows handoff to the world thread.
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        try:
            self._db.execute("PRAGMA journal_mode = WAL")
            self._db.execute("PRAGMA synchronous = NORMAL")
            self._db.execute("PRAGMA foreign_keys = ON")
            self._init_schema()
        except BaseException:
            self._db.close()
            raise

    def _init_schema(self) -> None:
        with self.transaction():
            found = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
            if self._db.execute(found).fetchone():
                self._migrate(self._meta("schema_version"))
                return
            for statement in _SCHEMA:
                self._db.execute(statement)
            self._db.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [("schema_version", SCHEMA_VERSION), ("next_id", 0)],
            )

    def _migrate(self, version) -> None:
        """Migrate an existing store from ``version`` to ``SCHEMA_VERSION`` inside the active transaction.

        Raises ``StoreError`` if ``version`` is older than ``OLDEST_SCHEMA`` or newer than ``SCHEMA_VERSION``.
        """
        if version == SCHEMA_VERSION:
            return
        if isinstance(version, int) and version < OLDEST_SCHEMA:
            raise StoreError(
                f"{os.fspath(self.path)} uses schema version {version}, before version {OLDEST_SCHEMA}. "
                "This version of Moot can't open it."
            )
        if not isinstance(version, int) or version > SCHEMA_VERSION:
            raise StoreError(f"{self.path} has schema version {version}, not {SCHEMA_VERSION}")
        if self.migrate:  # leave older schema untouched until bring_up_to_date() when False
            self._bring(version)

    def _bring(self, version: int) -> None:
        """Run sequential ``_MIGRATIONS`` from ``version`` to ``SCHEMA_VERSION`` in the open transaction."""
        while version < SCHEMA_VERSION:
            for statement in _MIGRATIONS[version]:
                self._db.execute(statement)
            version += 1
        self._db.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (version,))

    def schema_version(self) -> int:
        """Return the stored schema version (may lag ``SCHEMA_VERSION`` when ``migrate=False``)."""
        version = self._meta("schema_version")
        if version is None:
            raise StoreError("store is missing schema_version metadata")
        return int(version)

    def bring_up_to_date(self) -> None:
        """Apply pending schema migrations to a store opened with ``migrate=False``.

        Joins any active caller transaction so migrations and writes commit atomically; no-op if current.
        """
        with self.transaction():
            version = self._meta("schema_version")
            if isinstance(version, int) and version != SCHEMA_VERSION:
                self._bring(version)

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run writes in a ``BEGIN IMMEDIATE`` transaction, joining an outer transaction if nested."""
        if self._db.in_transaction:
            yield
            return
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    def _meta(self, key: str):
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]
