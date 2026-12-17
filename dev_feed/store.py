"""SQLite state: each feed module keeps its records in its own tables, through this record API."""

import dataclasses
import functools
import json
import sqlite3
import threading
from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Concatenate, get_origin, get_type_hints

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


def _locked[**P, R](method: Callable[Concatenate["Store", P], R]) -> Callable[Concatenate["Store", P], R]:
    """The server shares one connection between its request threads."""

    @functools.wraps(method)
    def wrapper(self: "Store", *args: P.args, **kwargs: P.kwargs) -> R:
        with self.lock:
            return method(self, *args, **kwargs)

    return wrapper


def _column(value: object) -> object:
    """A record's field as SQLite stores it: lists and dicts as JSON text."""
    return json.dumps(value) if isinstance(value, list | dict) else value


def _value(annotation: object, value: object) -> object:
    """A stored column as the record's field: JSON text back to lists and dicts, 0/1 to booleans."""
    kind = get_origin(annotation) or annotation
    if kind in (list, dict) and isinstance(value, str):
        return json.loads(value)
    if kind is bool:
        return bool(value)
    return value


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        # Autocommit: each write is kept at once, unless it's in a `transaction()`.
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        # Tables whose rows are pruned by their `published` column.
        self.dated: list[str] = []

    @_locked
    def close(self) -> None:
        self.db.close()

    @_locked
    def create_tables(self, schema: str, dated: Sequence[str] = ()) -> None:
        """A module's own tables (CREATE TABLE IF NOT EXISTS ...); `dated` ones are pruned by their `published`."""
        self.db.executescript(schema)
        self.dated += [table for table in dated if table not in self.dated]

    @contextmanager
    def transaction(self) -> Generator[None]:
        """Writes that are kept together or not at all."""
        with self.lock:
            self.db.execute("BEGIN")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    @_locked
    def insert(self, table: str, records: Iterable["DataclassInstance"]) -> int:
        """Add records whose key isn't stored yet; return how many were new."""
        added = 0
        for record in records:
            values = {f.name: _column(getattr(record, f.name)) for f in dataclasses.fields(record)}
            names = ", ".join(values)
            marks = ", ".join("?" * len(values))
            added += self.db.execute(
                f"INSERT OR IGNORE INTO {table} ({names}) VALUES ({marks})", tuple(values.values())
            ).rowcount
        return added

    @_locked
    def save(self, table: str, record: "DataclassInstance") -> None:
        """Add a record, or replace the stored one with the same key."""
        values = {f.name: _column(getattr(record, f.name)) for f in dataclasses.fields(record)}
        names = ", ".join(values)
        marks = ", ".join("?" * len(values))
        self.db.execute(f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({marks})", tuple(values.values()))

    @_locked
    def select[T: "DataclassInstance"](self, cls: type[T], query: str, params: Sequence[object] = ()) -> list[T]:
        """The rows `query` selects, as `cls` records (it selects their columns by the records' field names)."""
        types = get_type_hints(cls)
        cursor = self.db.execute(query, tuple(params))
        names = [column[0] for column in cursor.description]
        return [
            cls(**{name: _value(types[name], value) for name, value in zip(names, row, strict=True) if name in types})
            for row in cursor
        ]

    @_locked
    def exists(self, query: str, params: Sequence[object] = ()) -> bool:
        return self.db.execute(query, tuple(params)).fetchone() is not None

    def prune(self, before: str) -> None:
        with self.transaction():
            for table in self.dated:
                self.db.execute(f"DELETE FROM {table} WHERE published < ?", (before,))

    @_locked
    def execute(self, query: str, params: Sequence[object] = ()) -> None:
        self.db.execute(query, tuple(params))
