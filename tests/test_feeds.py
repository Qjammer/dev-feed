import tempfile
import unittest
from pathlib import Path

from dev_feed.cli import CliError
from dev_feed.config import settings
from dev_feed.feeds import Backoff, Feeds, HostUnavailable, NotFound, next_backoff
from dev_feed.store import Store


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Host:
    """A feed's refresh: stores one row per successful call, or fails the way gh/bkt do."""

    def __init__(self) -> None:
        self.calls = 0
        self.stored = []
        self.error = None

    def refresh(self) -> None:
        self.calls += 1
        if self.error:
            raise self.error
        self.stored.append({"n": self.calls})


class FeedsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")
        self.clock = Clock()
        self.feeds = Feeds(self.store, self.clock)
        self.host = Host()

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def serve(self, key: tuple = ("pr", "o/r", 1)) -> bytes:
        return self.feeds.serve(
            "github", key, self.host.refresh, lambda: list(self.host.stored), lambda rows: repr(rows).encode()
        )

    def test_refreshed_then_rendered(self) -> None:
        self.assertEqual(self.serve(), b"[{'n': 1}]")

    def test_a_fresh_feed_is_served_from_the_store(self) -> None:
        self.serve()
        self.clock.now += settings.cache_seconds - 1
        self.serve()
        self.assertEqual(self.host.calls, 1)

        self.clock.now += 1
        self.serve()
        self.assertEqual(self.host.calls, 2)

    def test_each_feed_has_its_own_cache(self) -> None:
        self.serve(("pr", "o/r", 1))
        self.serve(("pr", "o/r", 2))

        self.assertEqual(self.host.calls, 2)

    def test_host_failure_serves_what_is_stored(self) -> None:
        first = self.serve()
        self.clock.now += 300
        self.host.error = CliError(["gh", "api", "x"], "error connecting to api.github.com")

        self.assertEqual(self.serve(), first)

    def test_host_failure_with_nothing_stored(self) -> None:
        self.host.error = CliError(["gh", "api", "x"], "error connecting to api.github.com")

        with self.assertRaises(HostUnavailable) as caught:
            self.serve()

        self.assertIn("error connecting", str(caught.exception))

    def test_unknown_on_the_host(self) -> None:
        self.host.error = CliError(["gh", "api", "x"], "gh: Not Found (HTTP 404)")

        with self.assertRaises(NotFound):
            self.serve()

    def test_rate_limit_backs_off_the_host(self) -> None:
        self.serve()
        self.clock.now += 300
        self.host.error = CliError(["gh", "api", "x"], "HTTP 403: API rate limit exceeded")
        self.serve()
        self.host.error = None
        self.clock.now += 300

        self.assertEqual(self.serve(), b"[{'n': 1}]")  # served from what's stored
        self.assertEqual(self.host.calls, 2)  # the third request didn't ask GitHub
        self.assertEqual([b.host for b in self.store.select(Backoff, "SELECT * FROM host_backoffs")], ["github"])

    def test_a_refresh_after_the_backoff_clears_it(self) -> None:
        self.store.save("host_backoffs", Backoff("github", "2026-01-01T00:00:00Z", 60))

        self.serve()

        self.assertEqual(self.host.calls, 1)
        self.assertEqual(self.store.select(Backoff, "SELECT * FROM host_backoffs"), [])

    def test_each_backoff_is_twice_as_long_up_to_the_maximum(self) -> None:
        first = next_backoff("github", None, "2026-10-27T12:00:00Z")
        second = next_backoff("github", first, "2026-10-27T12:15:00Z")
        longest = next_backoff("github", Backoff("github", "", settings.backoff_max_seconds), "2026-10-27T12:00:00Z")

        self.assertEqual((first.seconds, first.until), (settings.backoff_min_seconds, "2026-10-27T12:15:00Z"))
        self.assertEqual((second.seconds, second.until), (2 * settings.backoff_min_seconds, "2026-10-27T12:45:00Z"))
        self.assertEqual(longest.seconds, settings.backoff_max_seconds)
