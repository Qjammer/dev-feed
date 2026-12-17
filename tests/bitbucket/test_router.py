from tests.helpers import RouterTestCase

APOLLO = "example-team/app"
ORGS = "example-team/example-pipelines"


class BitbucketRouterTest(RouterTestCase):
    def test_pr(self) -> None:
        self.assertEqual(self.call(f"/bitbucket.org/{APOLLO}/pull-requests/818"), ("bitbucket", "pr", APOLLO, 818))

    def test_discovery_feeds(self) -> None:
        self.assertEqual(self.call(f"/bitbucket.org/{APOLLO}/pr/new"), ("bitbucket", "new_prs", APOLLO))
        self.assertEqual(self.call(f"/bitbucket.org/{APOLLO}/pr-reviewers/new"), ("bitbucket", "new_reviewers", APOLLO))

    def test_branches_with_slashes(self) -> None:
        self.assertEqual(
            self.call(f"/bitbucket.org/{APOLLO}/branch/chore/create-apollo-proxy"),
            ("bitbucket", "branch", APOLLO, "chore/create-apollo-proxy"),
        )

    def test_ci(self) -> None:
        self.assertEqual(self.call(f"/bitbucket.org/{ORGS}/pipelines/new"), ("bitbucket", "new_runs", ORGS))
        self.assertEqual(self.call(f"/bitbucket.org/{ORGS}/pipelines/results/6866"), ("bitbucket", "run", ORGS, 6866))

    def test_anything_else_is_not_a_feed(self) -> None:
        for path in [
            f"/bitbucket.org/{APOLLO}/pull/818",
            f"/bitbucket.org/{APOLLO}/pull-requests/new",
            f"/bitbucket.org/{APOLLO}/branch/",
            f"/bitbucket.org/{ORGS}/pipelines/results/0",
        ]:
            self.assert_not_a_feed(path)
