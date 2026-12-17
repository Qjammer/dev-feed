"""What every feed does, whatever its host: refresh from the host at most every CACHE_SECONDS (one refresh at a time
per feed, none while the host backs off after a rate limit), then render from the store, or from what's stored when
the host fails."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from dev_feed.atom import Entry
from dev_feed.cli import CliError
from dev_feed.config import settings
from dev_feed.formats import now_iso
from dev_feed.store import Store

log = logging.getLogger("dev_feed.feeds")

SCHEMA = """
CREATE TABLE IF NOT EXISTS host_backoffs (host TEXT PRIMARY KEY, until TEXT NOT NULL, seconds INTEGER NOT NULL);
"""


@dataclass(frozen=True)
class Backoff:
    """A host that rate-limited a refresh: no refreshes from it until `until`."""

    host: str
    until: str
    seconds: int


def next_backoff(host: str, previous: Backoff | None, at: str) -> Backoff:
    """Back off from `host` twice as long as the previous time (up to the maximum)."""
    seconds = min(previous.seconds * 2 if previous else settings.backoff_min_seconds, settings.backoff_max_seconds)
    until = datetime.fromisoformat(at) + timedelta(seconds=seconds)
    return Backoff(host, until.strftime("%Y-%m-%dT%H:%M:%SZ"), seconds)


class NotFound(Exception):
    """The host doesn't know what the feed follows."""


class HostUnavailable(Exception):
    """The host failed, and nothing is stored for the feed yet."""


class Feeds:
    def __init__(self, store: Store, clock: Callable[[], float] = time.monotonic) -> None:
        self.store = store
        self.clock = clock
        self.lock = threading.Lock()
        self.feed_locks: dict[tuple, threading.Lock] = {}
        self.refreshed: dict[tuple, float] = {}
        store.create_tables(SCHEMA)

    def serve(
        self,
        host: str,
        key: tuple,
        refresh: Callable[[], None],
        entries: Callable[[], list[Entry]],
        render: Callable[[list[Entry]], bytes],
    ) -> bytes:
        """The feed `key` of `host` as Atom: `refresh` brings its entries up to date in the store, `entries` reads them,
        `render` makes the feed."""
        key = (host, *key)
        with self._feed_lock(key):
            error = self._refresh(host, key, refresh)
            if error and error.not_found:
                raise NotFound(f"{host} doesn't know this: {error}")
            found = entries()
            if error and not found:
                raise HostUnavailable(f"Couldn't read {host}: {error}")
        return render(found)

    def _feed_lock(self, key: tuple) -> threading.Lock:
        # Requests for the same feed (several sessions following one PR) wait for one refresh.
        with self.lock:
            return self.feed_locks.setdefault(key, threading.Lock())

    def _refresh(self, host: str, key: tuple, refresh: Callable[[], None]) -> CliError | None:
        """Bring the feed up to date unless it's fresh or the host is backing off. Returns the host's error, if any."""
        last = self.refreshed.get(key)
        if last is not None and self.clock() - last < settings.cache_seconds:
            return None
        found = self.store.select(Backoff, "SELECT * FROM host_backoffs WHERE host=?", (host,))
        backoff = found[0] if found else None
        if backoff and backoff.until > now_iso():
            return CliError([host], f"rate limited, backing off until {backoff.until}")
        started = time.monotonic()
        try:
            refresh()
        except CliError as error:
            if error.rate_limited:
                self.store.save("host_backoffs", next_backoff(host, backoff, now_iso()))
            log.warning("%s: %s", " ".join(map(str, key)), error)
            return error
        self.refreshed[key] = self.clock()
        if backoff:
            self.store.execute("DELETE FROM host_backoffs WHERE host=?", (host,))
        log.info("refreshed %s in %.1fs", " ".join(map(str, key)), time.monotonic() - started)
        return None
