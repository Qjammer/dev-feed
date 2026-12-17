import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from dev_feed.feeds import Feeds
from dev_feed.jira import sprint as jira_sprint
from dev_feed.jira.service import JiraService
from dev_feed.jira.sprint import JiraSprints
from dev_feed.store import Store
from tests.helpers import NS, FakeJiraApi, child, fixture


class FakeSprints(JiraSprints):
    """Stores two open sprints of ABC and three of XYZ."""

    def __init__(self, store: Store) -> None:
        super().__init__(FakeJiraApi({}), store)

    def refresh_new_sprints(self, project: str) -> None:
        sprints = fixture("jira/sprints_open.json")["values"]
        self.store.insert(
            "jira_sprint_events",
            jira_sprint.new_sprint_events(sprints[:2], "ABC") + jira_sprint.new_sprint_events(sprints[2:], "XYZ"),
        )


class JiraServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")
        self.service = JiraService(FakeJiraApi({}), self.store, Feeds(self.store))
        self.service.sprints = FakeSprints(self.store)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_new_sprints_are_the_projects_own(self) -> None:
        root = ET.fromstring(self.service.new_sprints("ABC"))

        self.assertEqual(root.findtext("a:title", namespaces=NS), "New sprints in ABC")
        self.assertEqual([child(e, "df:event").get("sprint") for e in root.findall("a:entry", NS)], ["8839", "8718"])
