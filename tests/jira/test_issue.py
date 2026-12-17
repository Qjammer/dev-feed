import tempfile
import unittest
from pathlib import Path

from dev_feed.cli import CliError
from dev_feed.jira import issue as jira_issue
from dev_feed.jira.issue import JiraIssues
from dev_feed.store import Store
from tests.helpers import FakeJiraApi, fixture

PAU = "602a43dcdb8be90069f0aa30"


def issue(name: str = "issue.json") -> dict:
    return fixture(f"jira/{name}")


class IssueTest(unittest.TestCase):
    def setUp(self) -> None:
        self.issue = issue()

    def test_creation_comments_and_changes(self) -> None:
        events = jira_issue.issue_events(self.issue)

        summary = [(e.type, e.state, e.author_name, e.published) for e in events]
        self.assertEqual(
            summary,
            [
                ("issue", "created", "Bob Example", "2026-11-17T09:14:28Z"),
                ("issue", "changed", "Dave Example", "2026-11-17T12:06:38Z"),
                ("issue", "changed", "Automation for Jira", "2026-11-17T12:06:39Z"),
                ("comment", "", "Dave Example", "2026-11-17T12:12:30Z"),
            ],
        )
        created, status, assignee, comment = events
        self.assertEqual(created.author, PAU)
        self.assertEqual((created.issuetype, created.parent), ("Subtask", self.issue["fields"]["parent"]["key"]))
        self.assertTrue(created.title.startswith('[ABC-10096] Bob Example created Subtask "'))
        self.assertEqual(created.id, f"tag:dev-feed,2026:jira/ABC/10096/issue/created/{self.issue['id']}")
        self.assertEqual(status.title, "[ABC-10096] Dave Example moved it from To Do to Synthetic text 360")
        self.assertEqual((status.field, status.status), ("status", "Synthetic text 360"))
        self.assertEqual(status.id, "tag:dev-feed,2026:jira/ABC/10096/issue/changed/2330625/0")
        self.assertEqual(assignee.title, "[ABC-10096] Automation for Jira assigned it to Dave Example")
        self.assertEqual(comment.content, self.issue["fields"]["comment"]["comments"][0]["body"])
        comment_id = comment.id.rsplit("/", 1)[-1]
        self.assertEqual(comment.url, f"https://example.atlassian.net/browse/ABC-10096?focusedCommentId={comment_id}")

    def test_noise_is_ignored_and_sprint_and_parent_moves_are_named(self) -> None:
        child = next(i for i in issue("sprint_issues.json")["issues"] if i["key"] == "ABC-10044")

        changes = [e for e in jira_issue.issue_events(child) if e.state == "changed"]

        self.assertFalse({e.field for e in changes} & {"Rank", "Clasificación"})
        sprint = next(e for e in changes if e.field == "Sprint")
        self.assertEqual(sprint.sprint, "8718")
        self.assertIn("moved it to sprint", sprint.title)

        moved = next(i for i in issue("epic_children.json")["issues"] if i["key"] == "ABC-10031")
        parent = next(e for e in jira_issue.issue_events(moved) if e.field == "IssueParentAssociation")
        self.assertEqual(parent.title, "[ABC-10031] Carol Example moved it under ABC-9867")

    def test_a_status_change_entry(self) -> None:
        status = next(e for e in jira_issue.issue_events(self.issue) if e.field == "status")

        entry = status.entry()

        self.assertEqual(
            entry.terms,
            [
                "host:jira",
                "project:ABC",
                "issue:https://example.atlassian.net/browse/ABC-10096",
                "type:issue",
                "state:changed",
                f"author:{status.author}",
                "field:status",
                "status:Synthetic text 360",
            ],
        )
        self.assertEqual(entry.subject_url, "https://example.atlassian.net/browse/ABC-10096")


class EpicTest(unittest.TestCase):
    def test_children_added_by_a_move_or_created_in_the_epic(self) -> None:
        epic = jira_issue.issue_from(issue("epic.json"))

        events = jira_issue.epic_child_events(epic, issue("epic_children.json")["issues"])

        self.assertEqual(
            [(e.added_issue.rsplit("/", 1)[-1], e.published) for e in events],
            [
                ("ABC-10031", "2026-11-12T10:35:18Z"),
                ("ABC-9993", "2026-11-06T10:07:03Z"),
                ("ABC-9920", "2026-10-26T15:49:44Z"),
                ("ABC-9919", "2026-10-26T15:49:41Z"),
                ("ABC-9918", "2026-10-26T15:49:33Z"),
            ],
        )
        self.assertTrue(all((e.type, e.state, e.number) == ("issue", "added", 9867) for e in events))
        self.assertIn('[ABC-9867] Carol Example added ABC-10031 "', events[0].title)
        self.assertIn('[ABC-9867] Carol Example created ABC-9920 "', events[2].title)
        self.assertEqual(events[0].id, "tag:dev-feed,2026:jira/ABC/9867/issue/added/ABC-10031/2322565")
        self.assertEqual(events[2].id, "tag:dev-feed,2026:jira/ABC/9867/issue/added/ABC-9920/created")
        self.assertIn("issue:https://example.atlassian.net/browse/ABC-10031", events[0].entry().terms)


class NewIssuesTest(unittest.TestCase):
    def test_new_issues_are_their_creations(self) -> None:
        events = [jira_issue.created_event(i) for i in issue("new_issues.json")["issues"]]

        self.assertEqual(
            [(e.number, e.type, e.state, e.issuetype) for e in events],
            [(n, "issue", "created", "Subtask") for n in (10113, 10112, 10111, 10110, 10109)],
        )
        self.assertEqual(events[0].parent, "ABC-9995")


class JiraIssuesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def kinds(self, issues: JiraIssues, project: str, number: int) -> list[str]:
        return [entry.title.split("] ", 1)[1] for entry in issues.entries(project, number, 100)]

    def test_an_issue_is_one_call(self) -> None:
        api = FakeJiraApi({"/rest/api/2/issue/ABC-10096": fixture("jira/issue.json")})
        issues = JiraIssues(api, self.store)

        issues.refresh_issue("ABC", 10096)

        self.assertEqual(len(api.calls), 1)
        self.assertIn("expand=changelog", api.calls[0][1])
        self.assertEqual(
            [e.attributes["type"] for e in issues.entries("ABC", 10096, 100)], ["comment", "issue", "issue", "issue"]
        )

    def test_an_epic_also_finds_issues_added_to_it(self) -> None:
        api = FakeJiraApi(
            {
                "/rest/api/2/issue/ABC-9867": fixture("jira/epic.json"),
                "parent = ABC-9867": fixture("jira/epic_children.json") | {"nextPageToken": None},
            }
        )
        issues = JiraIssues(api, self.store)

        issues.refresh_issue("ABC", 9867)
        issues.refresh_issue("ABC", 9867)

        added = [e for e in issues.entries("ABC", 9867, 100) if e.attributes["state"] == "added"]
        self.assertEqual(len(added), 5)
        second_search = api.calls[3][2]["jql"]
        self.assertTrue(second_search.startswith("parent = ABC-9867 AND updated >= "), second_search)

    def test_an_issue_moved_to_another_project_is_not_served(self) -> None:
        moved = fixture("jira/issue.json") | {"key": "XYZ-12"}
        api = FakeJiraApi({"/rest/api/2/issue/ABC-10096": moved})

        with self.assertRaises(CliError) as caught:
            JiraIssues(api, self.store).refresh_issue("ABC", 10096)

        self.assertTrue(caught.exception.not_found)

    def test_new_issues(self) -> None:
        api = FakeJiraApi({"project = ABC ORDER BY created DESC": fixture("jira/new_issues.json")})
        issues = JiraIssues(api, self.store)

        issues.refresh_new_issues("ABC")

        self.assertEqual(len(issues.new_issue_entries("ABC", 100)), 5)
        self.assertEqual(issues.new_issue_entries("XYZ", 100), [])
