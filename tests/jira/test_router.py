from tests.helpers import RouterTestCase

SITE = "/example.atlassian.net"


class JiraRouterTest(RouterTestCase):
    def test_issues_of_any_project(self) -> None:
        self.assertEqual(self.call(f"{SITE}/browse/ABC-9905"), ("jira", "issue", "ABC", 9905))
        self.assertEqual(self.call(f"{SITE}/browse/XYZ-12"), ("jira", "issue", "XYZ", 12))

    def test_discovery_feeds(self) -> None:
        self.assertEqual(self.call(f"{SITE}/browse/ABC/issue/new"), ("jira", "new_issues", "ABC"))
        self.assertEqual(self.call(f"{SITE}/browse/DEVOPS/sprint/new"), ("jira", "new_sprints", "DEVOPS"))

    def test_sprint(self) -> None:
        self.assertEqual(self.call(f"{SITE}/sprint/8718"), ("jira", "sprint", 8718))

    def test_anything_else_is_not_a_feed(self) -> None:
        for path in [
            f"{SITE}/browse/abc-9905",
            f"{SITE}/browse/ABC",
            f"{SITE}/browse/ABC/new",
            f"{SITE}/sprint/0",
            "/other.atlassian.net/browse/ABC-9905",
        ]:
            self.assert_not_a_feed(path)
