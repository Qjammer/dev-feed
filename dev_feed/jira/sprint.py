"""Jira sprint feeds: one sprint's lifecycle and the issues added to it, and a project's new sprints."""

from dataclasses import dataclass

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.config import settings
from dev_feed.formats import iso, now_iso
from dev_feed.jira.api import ISSUE_FIELDS, JiraApi
from dev_feed.jira.entries import addition, ids, jql_time
from dev_feed.store import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS jira_sprints (number INTEGER PRIMARY KEY, refreshed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jira_sprint_events (
    id TEXT PRIMARY KEY, sprint INTEGER NOT NULL, sprint_name TEXT NOT NULL, sprint_url TEXT NOT NULL,
    project TEXT NOT NULL, type TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL, author_name TEXT NOT NULL,
    published TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, issue TEXT NOT NULL, issuetype TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jira_sprint_events_sprint ON jira_sprint_events (sprint);
CREATE INDEX IF NOT EXISTS jira_sprint_events_kind ON jira_sprint_events (project, type, state);
"""


@dataclass(frozen=True)
class Sprint:
    number: int
    name: str
    project: str  # of the board the sprint was created on
    url: str


@dataclass(frozen=True)
class SprintEvent:
    """An entry of a sprint's feed: its creation, start or completion, or an issue added to it."""

    id: str
    sprint: int
    sprint_name: str
    sprint_url: str
    # The sprint's project; for an issue added to it, the issue's.
    project: str
    type: str  # sprint, issue
    state: str  # sprint: created, started, completed; issue: added
    author: str
    author_name: str
    published: str
    url: str
    title: str
    # The issue added to the sprint.
    issue: str = ""
    issuetype: str = ""

    def entry(self) -> Entry:
        terms = ["host:jira", f"project:{self.project}", f"sprint:{self.sprint}"]
        terms += [f"issue:{self.issue}"] if self.issue else []
        terms += [f"type:{self.type}", f"state:{self.state}"]
        terms += [f"author:{self.author}"] if self.author else []
        terms += [f"issuetype:{self.issuetype}"] if self.issuetype else []
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author_name,
            url=self.url,
            subject_title=self.sprint_name,
            subject_url=self.sprint_url,
            content="",
            terms=terms,
            attributes={
                "host": "jira",
                "project": self.project,
                "sprint": self.sprint,
                "type": self.type,
                "state": self.state,
                "author": self.author,
                "author-name": self.author_name,
                "issuetype": self.issuetype,
            },
        )


@dataclass(frozen=True)
class SprintRefresh:
    number: int
    refreshed_at: str


def sprint_from(sprint: dict, project: str) -> Sprint:
    board = sprint["originBoardId"]
    config = settings.jira
    if config is None:
        raise RuntimeError("Jira is not configured")
    url = f"https://{config.site}/jira/software/projects/{project}/boards/{board}?sprint={sprint['id']}"
    return Sprint(sprint["id"], sprint["name"], project, url)


def sprint_events(sprint: dict, project: str) -> list[SprintEvent]:
    """A sprint's creation, start and completion, from the dates Jira keeps on it (it has no history)."""
    subject = sprint_from(sprint, project)
    moments = [("created", sprint.get("createdDate"))]
    if sprint["state"] in ("active", "closed"):
        moments.append(("started", sprint.get("startDate")))
    if sprint["state"] == "closed":
        moments.append(("completed", sprint.get("completeDate")))
    return [
        SprintEvent(
            id=f"{ID_PREFIX}jira/sprint/{subject.number}/sprint/{state}/{subject.number}",
            sprint=subject.number,
            sprint_name=subject.name,
            sprint_url=subject.url,
            project=project,
            type="sprint",
            state=state,
            author="",
            author_name="Jira",
            published=iso(date),
            url=subject.url,
            title=f"[{subject.name}] sprint {state}",
        )
        for state, date in moments
        if date
    ]


def sprint_join_events(sprint: Sprint, issues: list[dict], sprint_field: str) -> list[SprintEvent]:
    """Issues added to a sprint: a Sprint change in their history that adds it, or created in it."""
    number = str(sprint.number)
    additions = []
    for issue in issues:
        joins = [
            h
            for h in issue.get("changelog", {}).get("histories", [])
            if any(i["field"] == "Sprint" and number in ids(i.get("to")) - ids(i.get("from")) for i in h["items"])
        ]
        if joins:
            additions += [addition(issue, h) for h in joins]
        elif any(str(s["id"]) == number for s in issue["fields"].get(sprint_field) or []):
            additions.append(addition(issue, None))
    return [
        SprintEvent(
            id=f"{ID_PREFIX}jira/sprint/{sprint.number}/issue/{added.key}",
            sprint=sprint.number,
            sprint_name=sprint.name,
            sprint_url=sprint.url,
            project=added.project,
            type="issue",
            state="added",
            author=added.author,
            author_name=added.author_name,
            published=added.published,
            url=added.issue_url,
            title=f"[{sprint.name}] {added.author_name} {added.verb}",
            issue=added.issue_url,
            issuetype=added.issuetype,
        )
        for added in additions
    ]


def new_sprint_events(sprints: list[dict], project: str) -> list[SprintEvent]:
    return [e for sprint in sprints for e in sprint_events(sprint, project) if e.state == "created"]


def sprint_boards(boards: list[dict], project: str) -> list[int]:
    """The project's own boards that can have sprints (Jira also lists other projects' boards that show its issues)."""
    return [
        b["id"]
        for b in boards
        if b["type"] in ("scrum", "simple") and (b.get("location") or {}).get("projectKey") == project
    ]


class JiraSprints:
    def __init__(self, api: JiraApi, store: Store) -> None:
        self.api = api
        self.store = store
        self.board_projects: dict[int, str] = {}
        self.sprint_field = ""
        store.create_tables(SCHEMA, dated=["jira_sprint_events"])

    def refresh_new_sprints(self, project: str) -> None:
        project = project.upper()
        boards = self.api.get(f"/rest/agile/1.0/board?projectKeyOrId={project}")["values"]
        for board in sprint_boards(boards, project):
            sprints = self.api.get(f"/rest/agile/1.0/board/{board}/sprint?state=active,future&maxResults=50")["values"]
            self.store.insert("jira_sprint_events", new_sprint_events(sprints, project))

    def refresh_sprint(self, number: int) -> None:
        sprint = self.api.get(f"/rest/agile/1.0/sprint/{number}")
        project = self._board_project(sprint["originBoardId"])
        stored = self.store.select(SprintRefresh, "SELECT * FROM jira_sprints WHERE number=?", (number,))
        field = self._sprint_field()
        jql = f"sprint = {number}"
        if stored:
            jql += f' AND updated >= "{jql_time(stored[0].refreshed_at)}"'
        issues = self.api.search(jql + " ORDER BY updated DESC", [*ISSUE_FIELDS, field], "changelog")
        events = sprint_events(sprint, project) + sprint_join_events(sprint_from(sprint, project), issues, field)
        with self.store.transaction():
            self.store.insert("jira_sprint_events", events)
            self.store.save("jira_sprints", SprintRefresh(number, now_iso()))

    def entries(self, number: int, limit: int) -> list[Entry]:
        """A sprint's lifecycle and the issues added to it, newest first."""
        events = self.store.select(
            SprintEvent,
            "SELECT * FROM jira_sprint_events WHERE sprint=? ORDER BY published DESC, id DESC LIMIT ?",
            (number, limit),
        )
        return [e.entry() for e in events]

    def new_sprint_entries(self, project: str, limit: int) -> list[Entry]:
        """The creation of each sprint on a project's boards, newest first."""
        events = self.store.select(
            SprintEvent,
            "SELECT * FROM jira_sprint_events WHERE project=? AND type='sprint' AND state='created' "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (project, limit),
        )
        return [e.entry() for e in events]

    def _board_project(self, board: int) -> str:
        # The token can list boards but not read one on its own, so a sprint's board is looked up in the list of all
        # boards (about a hundred: a few calls, once per server start).
        if board not in self.board_projects:
            start = 0
            while True:
                page = self.api.get(f"/rest/agile/1.0/board?startAt={start}&maxResults=50")
                for b in page["values"]:
                    self.board_projects[b["id"]] = (b.get("location") or {}).get("projectKey", "")
                if page.get("isLast", True) or not page["values"]:
                    break
                start += len(page["values"])
        return self.board_projects.get(board, "")

    def _sprint_field(self) -> str:
        if not self.sprint_field:
            fields = self.api.get("/rest/api/2/field")
            self.sprint_field = next(
                f["id"]
                for f in fields
                if (f.get("schema") or {}).get("custom") == "com.pyxis.greenhopper.jira:gh-sprint"
            )
        return self.sprint_field
