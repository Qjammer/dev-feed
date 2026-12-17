import tempfile
import unittest
from pathlib import Path

from dev_feed.jira import sprint as jira_sprint
from dev_feed.jira.sprint import JiraSprints
from dev_feed.store import Store
from tests.helpers import FakeJiraApi, fixture

IRENE_ADDED = "2026-11-02T07:27:50Z"
FIELD = [{"id": "customfield_10020", "name": "Sprint", "schema": {"custom": "com.pyxis.greenhopper.jira:gh-sprint"}}]
SPRINT_URL = "https://example.atlassian.net/jira/software/projects/ABC/boards/11?sprint=8718"


def issue(name: str) -> dict:
    return fixture(f"jira/{name}")


class SprintTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sprint = fixture("jira/sprint.json")

    def test_created_and_started_from_its_dates(self) -> None:
        events = jira_sprint.sprint_events(self.sprint, "ABC")

        self.assertEqual(
            [(e.type, e.state, e.published) for e in events],
            [
                ("sprint", "created", "2026-09-22T12:31:51Z"),
                ("sprint", "started", "2026-11-16T08:40:46Z"),
            ],
        )
        started = events[1]
        self.assertEqual(started.title, "[Synthetic text 374] sprint started")
        self.assertEqual((started.project, started.sprint_url), ("ABC", SPRINT_URL))
        self.assertEqual(started.id, "tag:dev-feed,2026:jira/sprint/8718/sprint/started/8718")
        self.assertEqual(
            started.entry().terms, ["host:jira", "project:ABC", "sprint:8718", "type:sprint", "state:started"]
        )

    def test_a_completed_sprint(self) -> None:
        done = dict(self.sprint, state="closed", completeDate="2026-11-30T08:05:00.000Z")

        states = [e.state for e in jira_sprint.sprint_events(done, "ABC")]

        self.assertEqual(states, ["created", "started", "completed"])

    def test_issues_joining_the_sprint(self) -> None:
        sprint = jira_sprint.sprint_from(self.sprint, "ABC")

        events = jira_sprint.sprint_join_events(sprint, issue("sprint_issues.json")["issues"], "customfield_10020")

        self.assertEqual(
            [(e.issue.rsplit("/", 1)[-1], e.author_name, e.published) for e in events],
            [
                ("ABC-10074", "Bob Example", "2026-11-16T16:13:47Z"),
                ("ABC-10052", "Carol Example", "2026-11-16T08:27:51Z"),
                ("ABC-10044", "Erin Example", "2026-11-12T15:14:37Z"),
                ("ABC-9872", "Carol Example", "2026-11-02T07:27:51Z"),
                ("ABC-9871", "Carol Example", IRENE_ADDED),
            ],
        )
        self.assertTrue(all((e.type, e.state, e.sprint) == ("issue", "added", 8718) for e in events))
        self.assertIn('[Synthetic text 374] Bob Example added ABC-10074 "', events[0].title)
        terms = events[0].entry().terms
        self.assertEqual(
            terms[:5],
            [
                "host:jira",
                "project:ABC",
                "sprint:8718",
                "issue:https://example.atlassian.net/browse/ABC-10074",
                "type:issue",
            ],
        )
        self.assertIn("state:added", terms)

    def test_an_issue_created_in_the_sprint(self) -> None:
        created_in = dict(issue("sprint_issues.json")["issues"][0])
        created_in["changelog"] = {"histories": [], "total": 0, "maxResults": 0}
        sprint = jira_sprint.sprint_from(self.sprint, "ABC")

        events = jira_sprint.sprint_join_events(sprint, [created_in], "customfield_10020")

        self.assertEqual(
            [(e.id, e.published) for e in events],
            [("tag:dev-feed,2026:jira/sprint/8718/issue/added/ABC-10074/created", "2026-11-16T14:17:29Z")],
        )


class NewSprintsTest(unittest.TestCase):
    def test_new_sprints_are_their_creations(self) -> None:
        events = jira_sprint.new_sprint_events(fixture("jira/sprints_open.json")["values"], "ABC")

        self.assertEqual(
            [(e.sprint, e.state) for e in events],
            [(8718, "created"), (8839, "created"), (1760, "created"), (4273, "created"), (7398, "created")],
        )
        self.assertEqual(events[1].project, "ABC")

    def test_sprint_boards_of_the_project(self) -> None:
        self.assertEqual(jira_sprint.sprint_boards(fixture("jira/boards.json")["values"], "ABC"), [11])


class JiraSprintsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_a_sprint_with_its_issues(self) -> None:
        api = FakeJiraApi(
            {
                "/rest/agile/1.0/sprint/8718": fixture("jira/sprint.json"),
                "/rest/agile/1.0/board?startAt=0": fixture("jira/boards.json"),
                "/rest/api/2/field": FIELD,
                "sprint = 8718": fixture("jira/sprint_issues.json") | {"nextPageToken": None},
            }
        )
        sprints = JiraSprints(api, self.store)

        sprints.refresh_sprint(8718)

        kinds = [(e.attributes["type"], e.attributes["state"]) for e in sprints.entries(8718, 100)]
        self.assertEqual([k for k in kinds if k[0] == "sprint"], [("sprint", "started"), ("sprint", "created")])
        self.assertEqual(kinds.count(("issue", "added")), 5)

    def test_a_sprints_project_comes_from_the_board_list_read_once(self) -> None:
        api = FakeJiraApi(
            {
                "/rest/agile/1.0/sprint/8718": fixture("jira/sprint.json") | {"originBoardId": 101},  # a PDP board
                "/rest/agile/1.0/board?startAt=0": fixture("jira/boards.json"),
                "/rest/api/2/field": FIELD,
                "sprint = 8718": {"issues": []},
            }
        )
        sprints = JiraSprints(api, self.store)

        sprints.refresh_sprint(8718)
        sprints.refresh_sprint(8718)

        started = next(e for e in sprints.entries(8718, 100) if e.attributes["state"] == "started")
        self.assertIn("project:PDP", started.terms)
        self.assertIn("/projects/PDP/boards/101?sprint=8718", started.subject_url)
        self.assertEqual(len([c for c in api.calls if "/board?startAt" in c[1]]), 1)

    def test_new_sprints(self) -> None:
        api = FakeJiraApi(
            {
                "/rest/agile/1.0/board?projectKeyOrId=ABC": fixture("jira/boards.json"),
                "/rest/agile/1.0/board/11/sprint?state=active,future": fixture("jira/sprints_open.json"),
            }
        )
        sprints = JiraSprints(api, self.store)

        sprints.refresh_new_sprints("ABC")

        self.assertEqual(len(sprints.new_sprint_entries("ABC", 100)), 5)
        self.assertEqual(sprints.new_sprint_entries("XYZ", 100), [])
        self.assertEqual(len(api.calls), 2)  # the other projects' kanban boards aren't asked for sprints
