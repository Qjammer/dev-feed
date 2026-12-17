import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from dev_feed.bitbucket import pr as bitbucket_pr
from dev_feed.bitbucket.api import Bitbucket
from dev_feed.bitbucket.pr import BitbucketPrs
from dev_feed.bitbucket.service import BitbucketService
from dev_feed.feeds import Feeds
from dev_feed.store import Store
from tests.helpers import NS, FakeCli, child, fixture

APOLLO = "example-team/app"


class FakePrs(BitbucketPrs):
    """Stores app's recorded PR #818 and repo-wide reviewer changes."""

    def __init__(self, store: Store) -> None:
        self.store = store

    def refresh_new_prs(self, repo: str) -> None:
        item = fixture("bitbucket/pr_list_apollo818.json")["values"][0]
        pr = bitbucket_pr.pr_from_item(item)
        self.store.insert(
            "bitbucket_pr_events",
            bitbucket_pr.activity_events(pr, item, fixture("bitbucket/activity_apollo818.json")["values"], []),
        )

    def refresh_new_reviewers(self, repo: str) -> None:
        if repo == APOLLO:
            self.store.insert(
                "bitbucket_pr_events",
                bitbucket_pr.repo_reviewer_events(fixture("bitbucket/repo_activity_apollo.json")["values"]),
            )


def events(body: bytes) -> list[ET.Element]:
    return [child(e, "df:event") for e in ET.fromstring(body).findall("a:entry", NS)]


class BitbucketServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")
        self.service = BitbucketService(Bitbucket(FakeCli({})), self.store, Feeds(self.store))
        self.service.prs = FakePrs(self.store)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_new_prs_feed_has_only_openings(self) -> None:
        body = self.service.new_prs(APOLLO)

        self.assertEqual([(e.get("type"), e.get("state")) for e in events(body)], [("pr", "opened")])
        self.assertEqual(ET.fromstring(body).findtext("a:title", namespaces=NS), f"New PRs in {APOLLO}")

    def test_review_requests_feed_has_only_additions(self) -> None:
        body = self.service.new_reviewers(APOLLO)

        self.assertEqual([(e.get("type"), e.get("state")) for e in events(body)], [("reviewer", "added")] * 2)
        for entry in ET.fromstring(body).findall("a:entry", NS):
            terms = [c.attrib["term"] for c in entry.findall("a:category", NS)]
            self.assertEqual(len([t for t in terms if t.startswith("reviewer:{")]), 1)

    def test_empty_discovery_feed_is_valid(self) -> None:
        self.assertEqual(events(self.service.new_reviewers("example-team/api-solver")), [])
