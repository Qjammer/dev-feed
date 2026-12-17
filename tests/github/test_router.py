from tests.helpers import RouterTestCase

REPORTS = "Example-Org/reports"


class GitHubRouterTest(RouterTestCase):
    def test_pr(self) -> None:
        self.assertEqual(self.call(f"/github.com/{REPORTS}/pull/63"), ("github", "pr", REPORTS, 63))
        self.assertEqual(self.call("/github.com/Other-Org/tool/pull/7?x=1"), ("github", "pr", "Other-Org/tool", 7))

    def test_discovery_feeds(self) -> None:
        self.assertEqual(self.call(f"/github.com/{REPORTS}/pr/new"), ("github", "new_prs", REPORTS))
        self.assertEqual(self.call(f"/github.com/{REPORTS}/pr-reviewers/new"), ("github", "new_reviewers", REPORTS))

    def test_branches_with_slashes(self) -> None:
        self.assertEqual(self.call(f"/github.com/{REPORTS}/tree/main"), ("github", "branch", REPORTS, "main"))
        self.assertEqual(self.call(f"/github.com/{REPORTS}/tree/feature/x")[-1], "feature/x")
        self.assertEqual(self.call(f"/github.com/{REPORTS}/tree/feature%2Fx")[-1], "feature/x")

    def test_ci(self) -> None:
        self.assertEqual(self.call(f"/github.com/{REPORTS}/actions/new"), ("github", "new_runs", REPORTS))
        self.assertEqual(
            self.call(f"/github.com/{REPORTS}/actions/runs/44485725949"), ("github", "run", REPORTS, 44485725949)
        )

    def test_issues(self) -> None:
        self.assertEqual(self.call(f"/github.com/{REPORTS}/issues/701"), ("github", "issue", REPORTS, 701))
        self.assertEqual(self.call(f"/github.com/{REPORTS}/issues/new"), ("github", "new_issues", REPORTS))

    def test_anything_else_is_not_a_feed(self) -> None:
        for path in [
            f"/github.com/{REPORTS}",
            f"/github.com/{REPORTS}/pull/63/files",
            f"/github.com/{REPORTS}/pull/new",  # GitHub's own "new PR" page, not ours
            f"/github.com/{REPORTS}/pull-requests/63",
            f"/github.com/{REPORTS}/pull/63x",
            f"/github.com/{REPORTS}/pull/0",
            "/github.com/Example-Org/api%20reports/pull/63",
            "/github.com/%2E%2E/reports/pull/63",
            f"/github.com/{REPORTS}/tree/",
            f"/github.com/{REPORTS}/tree/a%2F..%2Fb",
            f"/github.com/{REPORTS}/tree/a%20b",
            f"/github.com/{REPORTS}/actions/runs/44485725949/job/1",
            f"/github.com/{REPORTS}/issues",
            f"/github.com/{REPORTS}/issues/0",
            f"/github.com/{REPORTS}/issues/new7",
            f"/github.com/{REPORTS}/issues/7/comments",
            f"/github.com/{REPORTS}/issue/new",  # Jira's spelling, not GitHub's
        ]:
            self.assert_not_a_feed(path)
