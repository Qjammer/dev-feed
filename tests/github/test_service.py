import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from dev_feed.cli import CliError
from dev_feed.feeds import Feeds, NotFound
from dev_feed.github import pr as github_pr
from dev_feed.github.api import GitHub
from dev_feed.github.pr import GitHubPrs
from dev_feed.github.service import GitHubService
from dev_feed.store import Store
from tests.helpers import NS, FakeCli, child, fixture

CM = "Example-Org/classroom"


class FakePrs(GitHubPrs):
    """Stores classroom#1187's recorded opening, approvals and merge."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.calls = []

    def refresh_pr(self, repo: str, number: int) -> None:
        self.calls.append((repo, number))
        pr = github_pr.pr_from_pull(fixture("github/pull_cm1187.json"))
        timeline = github_pr.timeline_events(pr, fixture("github/timeline_cm1187.json"))
        self.store.insert("github_pr_events", [e for e in timeline if e.type != "reviewer"])


def github_service(store: Store, prs: GitHubPrs) -> GitHubService:
    service = GitHubService(GitHub(FakeCli({})), store, Feeds(store))
    service.prs = prs
    return service


class GitHubServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")
        self.prs = FakePrs(self.store)
        self.service = github_service(self.store, self.prs)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_pr_feed(self) -> None:
        root = ET.fromstring(self.service.pr(CM, 1187))

        self.assertEqual(self.prs.calls, [(CM, 1187)])
        self.assertEqual(
            root.findtext("a:title", namespaces=NS),
            "classroom#1187: " + fixture("github/pull_cm1187.json")["title"],
        )
        self.assertEqual(
            [child(e, "df:event").get("type") for e in root.findall("a:entry", NS)], ["pr", "review", "review"]
        )

    def test_issue_feeds(self) -> None:
        listing = fixture("github/issues_new_opencode.json")
        pull = next(i for i in listing if "pull_request" in i)
        service = GitHubService(
            GitHub(
                FakeCli(
                    {
                        "/issues/11272/timeline": fixture("github/timeline_cli11272.json"),
                        "/issues/11272": fixture("github/issue_cli11272.json"),
                        "/issues?state=all": listing,
                        f"/issues/{pull['number']}": pull,
                        "/issues/9": CliError(["gh", "api"], "gh: Not Found (HTTP 404)"),
                    }
                )
            ),
            self.store,
            Feeds(self.store),
        )

        issue = ET.fromstring(service.issue("cli/cli", 11272))
        new = ET.fromstring(service.new_issues("anomalyco/opencode"))

        self.assertEqual(issue.findtext("a:title", namespaces=NS), "cli#11272: Include `isImmutable` in `release list`")
        self.assertEqual(len(issue.findall("a:entry", NS)), 23)
        self.assertEqual(new.findtext("a:title", namespaces=NS), "New issues in anomalyco/opencode")
        self.assertEqual(
            [child(e, "df:event").get("issue") for e in new.findall("a:entry", NS)],
            ["67992", "67986", "67981", "67979", "67977"],
        )
        for number in (pull["number"], 9):
            with self.assertRaises(NotFound):
                service.issue("anomalyco/opencode", number)

    def test_repo_case_doesnt_matter(self) -> None:
        self.service.pr(CM, 1187)

        root = ET.fromstring(self.service.pr(CM.lower(), 1187))

        self.assertEqual(len(root.findall("a:entry", NS)), 3)
        self.assertEqual(len(self.prs.calls), 1)  # same feed, still fresh
