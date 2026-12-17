"""Jira issue feeds: an issue's (or epic's) activity, and a project's new issues."""

from dataclasses import dataclass

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.cli import CliError
from dev_feed.config import settings
from dev_feed.formats import iso, now_iso
from dev_feed.jira.api import ISSUE_FIELDS, JiraApi
from dev_feed.jira.entries import Addition, addition, ids, issue_url, jql_time, person
from dev_feed.store import Store

PARENT_FIELDS = {"IssueParentAssociation", "Parent", "Epic Link"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jira_issues (
    project TEXT NOT NULL, number INTEGER NOT NULL, refreshed_at TEXT NOT NULL,
    PRIMARY KEY (project, number)
);
CREATE TABLE IF NOT EXISTS jira_issue_events (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, number INTEGER NOT NULL, issue_title TEXT NOT NULL,
    type TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL, author_name TEXT NOT NULL, published TEXT NOT NULL,
    url TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, issuetype TEXT NOT NULL, parent TEXT NOT NULL,
    field TEXT NOT NULL, status TEXT NOT NULL, sprint TEXT NOT NULL, added_issue TEXT NOT NULL,
    added_project TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jira_issue_events_issue ON jira_issue_events (project, number);
CREATE INDEX IF NOT EXISTS jira_issue_events_kind ON jira_issue_events (project, type, state);
"""


@dataclass(frozen=True)
class Issue:
    key: str
    title: str

    @property
    def project(self) -> str:
        return self.key.rsplit("-", 1)[0]

    @property
    def number(self) -> int:
        return int(self.key.rsplit("-", 1)[1])

    @property
    def url(self) -> str:
        return issue_url(self.key)


@dataclass(frozen=True)
class IssueEvent:
    """An entry of an issue's feed: its creation, a comment, a field change, or (for an epic) an issue added to it."""

    id: str
    project: str
    number: int
    issue_title: str
    type: str  # issue, comment
    state: str  # issue: created, changed, added
    author: str  # Atlassian account id
    author_name: str
    published: str
    url: str
    title: str
    content: str = ""
    issuetype: str = ""
    parent: str = ""
    field: str = ""
    status: str = ""
    sprint: str = ""
    # The issue added to the epic, and its project.
    added_issue: str = ""
    added_project: str = ""

    def entry(self) -> Entry:
        issue = Issue(f"{self.project}-{self.number}", self.issue_title)
        details = {
            "issuetype": self.issuetype,
            "field": self.field,
            "status": self.status,
            "sprint": self.sprint,
            "parent": self.parent,
        }
        terms = [
            "host:jira",
            f"project:{self.added_project or self.project}",
            f"issue:{self.added_issue or issue.url}",
            f"type:{self.type}",
        ]
        terms += [f"state:{self.state}"] if self.state else []
        terms += [f"author:{self.author}"] if self.author else []
        terms += [f"{name}:{value}" for name, value in details.items() if value]
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author_name,
            url=self.url,
            subject_title=self.issue_title,
            subject_url=issue.url,
            content=self.content,
            terms=terms,
            attributes={
                "host": "jira",
                "project": self.project,
                "issue": issue.key,
                "type": self.type,
                "state": self.state,
                "author": self.author,
                "author-name": self.author_name,
                **details,
            },
        )


@dataclass(frozen=True)
class IssueRefresh:
    project: str
    number: int
    refreshed_at: str


def _event(
    issue: Issue, type_: str, key: str, published: str, user: dict | None, verb: str, **fields: str
) -> IssueEvent:
    author, name = person(user)
    return IssueEvent(
        id=f"{ID_PREFIX}jira/{issue.project}/{issue.number}/{type_}/{key}",
        project=issue.project,
        number=issue.number,
        issue_title=issue.title,
        type=type_,
        author=author,
        author_name=name,
        published=iso(published),
        title=f"[{issue.key}] {name} {verb}",
        **{"url": issue.url, "state": "", **fields},
    )


def _short(text: str | None, limit: int = 80) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def issue_from(issue: dict) -> Issue:
    return Issue(issue["key"], issue["fields"]["summary"])


def created_event(issue: dict) -> IssueEvent:
    fields = issue["fields"]
    kind = fields["issuetype"]["name"]
    return _event(
        issue_from(issue),
        "issue",
        f"created/{issue['id']}",
        fields["created"],
        fields.get("creator") or fields.get("reporter"),
        f'created {kind} "{fields["summary"]}"',
        state="created",
        content=fields.get("description") or "",
        issuetype=kind,
        parent=(fields.get("parent") or {}).get("key", ""),
    )


def _change_verb(item: dict) -> str:
    field, before, after = item["field"], item.get("fromString") or "", item.get("toString") or ""
    if field == "status":
        return f"moved it from {before} to {after}"
    if field == "assignee":
        return f"assigned it to {after}" if after else "unassigned it"
    if field == "Sprint":
        return f"moved it to sprint {after}" if after else f"removed it from sprint {before}"
    if field in PARENT_FIELDS:
        return f"moved it under {after}" if after else f"took it out of {before}"
    if field == "summary":
        return f'renamed it to "{after}"'
    if field == "description":
        return "edited the description"
    return f"changed {field} from {_short(before, 40) or 'nothing'} to {_short(after, 40) or 'nothing'}"


def change_events(issue: Issue, histories: list[dict]) -> list[IssueEvent]:
    events = []
    for history in histories:
        for index, item in enumerate(history["items"]):
            field = item["field"]
            config = settings.jira
            if config is not None and field in config.ignored_fields:
                continue
            joined = ids(item.get("to")) - ids(item.get("from")) if field == "Sprint" else set()
            events.append(
                _event(
                    issue,
                    "issue",
                    f"changed/{history['id']}/{index}",
                    history["created"],
                    history.get("author"),
                    _change_verb(item),
                    state="changed",
                    content=(item.get("toString") or "") if field == "description" else "",
                    field=field,
                    status=(item.get("toString") or "") if field == "status" else "",
                    sprint=", ".join(sorted(joined)),
                )
            )
    return events


def comment_events(issue: Issue, comments: list[dict]) -> list[IssueEvent]:
    return [
        _event(
            issue,
            "comment",
            str(c["id"]),
            c["created"],
            c.get("author"),
            "commented",
            url=f"{issue.url}?focusedCommentId={c['id']}",
            content=c.get("body") or "",
        )
        for c in comments
    ]


def issue_events(
    issue: dict, comments: list[dict] | None = None, histories: list[dict] | None = None
) -> list[IssueEvent]:
    """An issue's creation, comments and changes. `comments` / `histories` replace the ones embedded in `issue`
    when those were cut short."""
    if comments is None:
        comments = issue["fields"].get("comment", {}).get("comments", [])
    if histories is None:
        histories = issue.get("changelog", {}).get("histories", [])
    subject = issue_from(issue)
    events = [created_event(issue), *change_events(subject, histories), *comment_events(subject, comments)]
    return sorted(events, key=lambda e: (e.published, e.id))


def _added_event(epic: Issue, added: Addition) -> IssueEvent:
    return IssueEvent(
        id=f"{ID_PREFIX}jira/{epic.project}/{epic.number}/issue/{added.key}",
        project=epic.project,
        number=epic.number,
        issue_title=epic.title,
        type="issue",
        state="added",
        author=added.author,
        author_name=added.author_name,
        published=added.published,
        url=added.issue_url,
        title=f"[{epic.key}] {added.author_name} {added.verb}",
        issuetype=added.issuetype,
        added_issue=added.issue_url,
        added_project=added.project,
    )


def epic_child_events(epic: Issue, children: list[dict]) -> list[IssueEvent]:
    """Issues added to an epic: moved under it (a parent change in the child's history), or created in it."""
    events = []
    for child in children:
        moves = [
            h
            for h in child.get("changelog", {}).get("histories", [])
            if any(i["field"] in PARENT_FIELDS and i.get("toString") == epic.key for i in h["items"])
        ]
        events += [_added_event(epic, addition(child, h)) for h in moves] or [_added_event(epic, addition(child, None))]
    return events


class JiraIssues:
    def __init__(self, api: JiraApi, store: Store) -> None:
        self.api = api
        self.store = store
        store.create_tables(SCHEMA, dated=["jira_issue_events"])

    def refresh_issue(self, project: str, number: int) -> None:
        key = f"{project.upper()}-{number}"
        issue = self.api.get(f"/rest/api/2/issue/{key}?expand=changelog&fields={','.join([*ISSUE_FIELDS, 'comment'])}")
        if issue["key"] != key:  # moved to another project: Jira answers for the old key with the new one
            raise CliError(["jira", "GET", key], f"Not Found (HTTP 404): {key} is now {issue['key']}")
        subject = issue_from(issue)
        refreshed = self._refreshed_at(subject)
        comments, changelog = issue["fields"]["comment"], issue["changelog"]
        all_comments = (
            comments["comments"]
            if comments["total"] <= len(comments["comments"])
            else self.api.get_all(f"/rest/api/2/issue/{key}/comment", "comments", comments["total"])
        )
        histories = (
            changelog["histories"]
            if changelog["total"] <= len(changelog["histories"])
            else self.api.get_all(f"/rest/api/2/issue/{key}/changelog", "values", changelog["total"])
        )
        events = issue_events(issue, all_comments, histories)
        if issue["fields"]["issuetype"].get("hierarchyLevel") == 1:  # an epic: issues added to it
            jql = f"parent = {issue['key']}"
            if refreshed:
                jql += f' AND updated >= "{jql_time(refreshed)}"'
            events += epic_child_events(
                subject, self.api.search(jql + " ORDER BY created DESC", ISSUE_FIELDS, "changelog")
            )
        with self.store.transaction():
            self.store.insert("jira_issue_events", events)
            self.store.save("jira_issues", IssueRefresh(subject.project, subject.number, now_iso()))

    def refresh_new_issues(self, project: str) -> None:
        issues = self.api.search(f"project = {project.upper()} ORDER BY created DESC", ISSUE_FIELDS, pages=1)
        self.store.insert("jira_issue_events", [created_event(issue) for issue in issues[:30]])

    def _refreshed_at(self, issue: Issue) -> str | None:
        found = self.store.select(
            IssueRefresh, "SELECT * FROM jira_issues WHERE project=? AND number=?", (issue.project, issue.number)
        )
        return found[0].refreshed_at if found else None

    def entries(self, project: str, number: int, limit: int) -> list[Entry]:
        """Everything on one issue, newest first."""
        events = self.store.select(
            IssueEvent,
            "SELECT * FROM jira_issue_events WHERE project=? AND number=? ORDER BY published DESC, id DESC LIMIT ?",
            (project, number, limit),
        )
        return [e.entry() for e in events]

    def new_issue_entries(self, project: str, limit: int) -> list[Entry]:
        """The creation of each issue in a project, newest first."""
        events = self.store.select(
            IssueEvent,
            "SELECT * FROM jira_issue_events WHERE project=? AND type='issue' AND state='created' "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (project, limit),
        )
        return [e.entry() for e in events]
