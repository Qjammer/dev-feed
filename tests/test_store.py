import sqlite3
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from dev_feed.store import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY, published TEXT NOT NULL, tags TEXT NOT NULL, line INTEGER
);
"""


@dataclass(frozen=True)
class Note:
    id: str
    published: str
    tags: list[str]
    line: int | None = None


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state.sqlite3"
        self.store = Store(self.path)
        self.store.create_tables(SCHEMA, dated=["notes"])

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def notes(self) -> list[Note]:
        return self.store.select(Note, "SELECT * FROM notes ORDER BY id")

    def test_records_come_back_as_they_were_stored(self) -> None:
        note = Note("a", "2026-10-27T12:00:00Z", ["x", "y"], 3)

        self.store.insert("notes", [note])

        self.assertEqual(self.notes(), [note])

    def test_a_write_is_kept_at_once(self) -> None:
        self.store.insert("notes", [Note("a", "2026-10-27T12:00:00Z", [])])

        other = sqlite3.connect(self.path)
        self.assertEqual(other.execute("SELECT id FROM notes").fetchall(), [("a",)])
        other.close()

    def test_inserting_a_stored_key_again_adds_nothing(self) -> None:
        first = self.store.insert("notes", [Note("a", "2026-10-27T12:00:00Z", [])])
        second = self.store.insert(
            "notes", [Note("a", "2026-10-27T13:00:00Z", ["changed"]), Note("b", "2026-10-27T13:00:00Z", [])]
        )

        self.assertEqual((first, second), (1, 1))
        self.assertEqual(self.notes()[0].tags, [])

    def test_saving_replaces_the_stored_record(self) -> None:
        self.store.save("notes", Note("a", "2026-10-27T12:00:00Z", []))
        self.store.save("notes", Note("a", "2026-10-27T12:00:00Z", ["changed"]))

        self.assertEqual([n.tags for n in self.notes()], [["changed"]])

    def test_a_failed_transaction_keeps_nothing(self) -> None:
        with self.assertRaises(RuntimeError), self.store.transaction():
            self.store.insert("notes", [Note("a", "2026-10-27T12:00:00Z", [])])
            raise RuntimeError

        self.assertEqual(self.notes(), [])

    def test_prune_drops_old_dated_records(self) -> None:
        self.store.insert("notes", [Note("a", "2026-10-27T11:00:00Z", []), Note("b", "2026-10-27T12:00:00Z", [])])

        self.store.prune("2026-10-27T11:30:00Z")

        self.assertEqual([n.id for n in self.notes()], ["b"])
