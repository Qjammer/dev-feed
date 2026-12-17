"""GitHub issue feeds: an issue's activity, and a repo's new issues.

An issue's entries come from its timeline. References from PRs and commits don't move the issue's `updated_at`, so
every refresh reads the timeline, from the page that holds the last item seen."""

from dataclasses import dataclass

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.cli import CliError
from dev_feed.formats import iso
from dev_feed.github.api import URL, GitHub
from dev_feed.store import Store

TIMELINE_PAGE = 100

SCHEMA = """
CREATE TABLE IF NOT EXISTS github_issues (
    repo TEXT NOT NULL, number INTEGER NOT NULL, seen INTEGER NOT NULL,
    PRIMARY KEY (repo, number)
);
CREATE TABLE IF NOT EXISTS github_issue_events (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, issue_title TEXT NOT NULL,
    issue_url TEXT NOT NULL, type TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL, published TEXT NOT NULL,
    url TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, reason TEXT NOT NULL, label TEXT NOT NULL,
    assignee TEXT NOT NULL, pr TEXT NOT NULL, commit_url TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS github_issue_events_issue ON github_issue_events (repo, number);
CREATE INDEX IF NOT EXISTS github_issue_events_kind ON github_issue_events (repo, type, state);
"""


@dataclass(frozen=True)
class Issue:
    """An issue as GitHub answers for it."""

    repo: str  # as GitHub spells it
    number: int
    title: str
    url: str

    @property
    def label(self) -> str:
        return f"{self.repo.split('/')[-1]}#{self.number}"


@dataclass(frozen=True)
class IssueRefresh:
    """What an issue's previous refresh saw."""

    repo: str
    number: int
    # How many timeline items it had read: the next refresh starts at the page that holds the last one.
    seen: int


@dataclass(frozen=True)
class IssueEvent:
    """An entry of an issue's feed."""

    id: str
    repo: str
    number: int
    issue_title: str
    issue_url: str
    type: str  # issue, comment, label, assignee, reference
    state: str  # issue: opened, closed, reopened, renamed; label and assignee: added, removed
    author: str  # GitHub login
    published: str
    url: str
    title: str
    content: str = ""
    reason: str = ""  # a close's: completed, not_planned, duplicate, ...
    label: str = ""
    assignee: str = ""
    # What a reference comes from: a PR, or a commit.
    pr: str = ""
    commit_url: str = ""

    def entry(self) -> Entry:
        terms = ["host:github", f"repo:{URL}{self.repo}", f"issue:{self.issue_url}", f"type:{self.type}"]
        terms += [f"state:{self.state}"] if self.state else []
        terms += [f"author:{self.author}"] if self.author else []
        terms += [f"reason:{self.reason}"] if self.reason else []
        terms += [f"label:{self.label}"] if self.label else []
        terms += [f"assignee:{self.assignee}"] if self.assignee else []
        terms += [f"pr:{self.pr}"] if self.pr else []
        terms += [f"commit:{self.commit_url}"] if self.commit_url else []
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author,
            url=self.url,
            subject_title=self.issue_title,
            subject_url=self.issue_url,
            content=self.content,
            terms=terms,
            attributes={
                "host": "github",
                "repo": self.repo,
                "issue": self.number,
                "type": self.type,
                "state": self.state,
                "author": self.author,
                "author-name": self.author,
                "reason": self.reason,
                "label": self.label,
                "assignee": self.assignee,
                "sha": self.commit_url.rsplit("/", 1)[-1] if self.commit_url else None,
            },
        )


def issue_from_api(item: dict) -> Issue:
    repo = item["repository_url"].split("/repos/", 1)[1]
    return Issue(repo, item["number"], item["title"], item["html_url"])


def _login(user: dict | None) -> str:
    return (user or {}).get("login", "")


def _event(
    issue: Issue,
    type_: str,
    key: str | int,
    published: str,
    login: str,
    verb: str,
    *,
    url: str = "",
    content: str = "",
    state: str = "",
    reason: str = "",
    label: str = "",
    assignee: str = "",
    pr: str = "",
    commit_url: str = "",
) -> IssueEvent:
    return IssueEvent(
        id=f"{ID_PREFIX}github/{issue.repo}/{issue.number}/{type_}/{key}",
        repo=issue.repo,
        number=issue.number,
        issue_title=issue.title,
        issue_url=issue.url,
        type=type_,
        state=state,
        author=login,
        published=iso(published),
        url=url or issue.url,
        title=f"[{issue.label}] {login} {verb}",
        content=content,
        reason=reason,
        label=label,
        assignee=assignee,
        pr=pr,
        commit_url=commit_url,
    )


def opened_event(item: dict) -> IssueEvent:
    """An issue's opening, from the issue itself (its feed) or a listing of the repo's issues (/issues/new)."""
    issue = issue_from_api(item)
    return _event(
        issue,
        "issue",
        f"opened/{issue.number}",
        item["created_at"],
        _login(item["user"]),
        f'opened "{issue.title}"',
        content=item.get("body") or "",
        state="opened",
    )


def new_issue_events(items: list[dict]) -> list[IssueEvent]:
    """The openings of the issues in a repo's `issues` listing, which also lists its PRs (left out)."""
    return [opened_event(item) for item in items if "pull_request" not in item]


def _commit_url(api_url: str) -> str:
    """https://api.github.com/repos/<owner>/<repo>/commits/<sha> as the commit's page."""
    repo, sha = api_url.split("/repos/", 1)[1].split("/commits/", 1)
    return f"{URL}{repo}/commit/{sha}"


def timeline_events(issue: Issue, timeline: list[dict]) -> list[IssueEvent]:
    events = []
    for item in timeline:
        kind = item.get("event")
        actor = _login(item.get("actor"))
        if kind == "commented":
            events.append(
                _event(
                    issue,
                    "comment",
                    item["id"],
                    item["created_at"],
                    _login(item.get("user")),
                    "commented",
                    url=item["html_url"],
                    content=item.get("body") or "",
                )
            )
        elif kind in ("labeled", "unlabeled"):
            name = item["label"]["name"]
            state = "added" if kind == "labeled" else "removed"
            verb = f"added the label {name}" if state == "added" else f"removed the label {name}"
            events.append(
                _event(
                    issue, "label", f"{state}/{item['id']}", item["created_at"], actor, verb, state=state, label=name
                )
            )
        elif kind in ("assigned", "unassigned"):
            assignee = _login(item.get("assignee"))
            state = "added" if kind == "assigned" else "removed"
            events.append(
                _event(
                    issue,
                    "assignee",
                    f"{state}/{item['id']}",
                    item["created_at"],
                    actor,
                    f"{kind} {assignee}",
                    state=state,
                    assignee=assignee,
                )
            )
        elif kind == "renamed":
            rename = item["rename"]
            events.append(
                _event(
                    issue,
                    "issue",
                    f"renamed/{item['id']}",
                    item["created_at"],
                    actor,
                    f'renamed it to "{rename["to"]}"',
                    content=f'"{rename["from"]}" → "{rename["to"]}"',
                    state="renamed",
                )
            )
        elif kind == "closed":
            # GitHub leaves the reason out of a close as completed.
            reason = item.get("state_reason") or "completed"
            verb = f"closed it as {reason.replace('_', ' ')}"
            events.append(
                _event(
                    issue,
                    "issue",
                    f"closed/{item['id']}",
                    item["created_at"],
                    actor,
                    verb,
                    state="closed",
                    reason=reason,
                )
            )
        elif kind == "reopened":
            events.append(
                _event(
                    issue, "issue", f"reopened/{item['id']}", item["created_at"], actor, "reopened it", state="reopened"
                )
            )
        elif kind == "cross-referenced" and (item["source"].get("issue") or {}).get("pull_request"):
            # A cross-reference has no id of its own: one entry per PR.
            source = item["source"]["issue"]
            name = source["repository"]["full_name"].split("/")[-1]
            events.append(
                _event(
                    issue,
                    "reference",
                    f"pr/{source['id']}",
                    item["created_at"],
                    actor,
                    f"referenced it in PR {name}#{source['number']}",
                    url=source["html_url"],
                    content=source["title"],
                    pr=source["html_url"],
                )
            )
        elif kind == "referenced" and item.get("commit_url"):
            commit_url = _commit_url(item["commit_url"])
            name = commit_url.split("/commit/")[0].rsplit("/", 1)[-1]
            events.append(
                _event(
                    issue,
                    "reference",
                    f"commit/{item['id']}",
                    item["created_at"],
                    actor,
                    f"referenced it in commit {name}@{item['commit_id'][:7]}",
                    url=commit_url,
                    commit_url=commit_url,
                )
            )
    return events


class GitHubIssues:
    def __init__(self, github: GitHub, store: Store) -> None:
        self.github = github
        self.store = store
        store.create_tables(SCHEMA, dated=["github_issue_events"])

    def refresh_issue(self, repo: str, number: int) -> None:
        path = f"repos/{repo}/issues/{number}"
        item = self.github.get(path)
        if "pull_request" in item:
            raise CliError(["gh", "api", path], f"Not Found (HTTP 404): #{number} is a pull request")
        issue = issue_from_api(item)  # the repo as GitHub spells it
        found = self.store.select(
            IssueRefresh, "SELECT * FROM github_issues WHERE repo=? AND number=?", (issue.repo, issue.number)
        )
        # The page that holds the last item seen, and what follows it.
        page = max((found[0].seen if found else 0) - 1, 0) // TIMELINE_PAGE + 1
        timeline = self._timeline(issue, page)
        if not timeline and page > 1:  # items were deleted since: read it all again
            page, timeline = 1, self._timeline(issue, 1)
        seen = (page - 1) * TIMELINE_PAGE + len(timeline)
        with self.store.transaction():
            self.store.insert("github_issue_events", [opened_event(item), *timeline_events(issue, timeline)])
            self.store.save("github_issues", IssueRefresh(issue.repo, issue.number, seen))

    def _timeline(self, issue: Issue, page: int) -> list[dict]:
        return self.github.get_all(
            f"repos/{issue.repo}/issues/{issue.number}/timeline?per_page={TIMELINE_PAGE}&page={page}"
        )

    def refresh_new_issues(self, repo: str) -> None:
        # A full page: the listing includes the repo's PRs, which are left out.
        items = self.github.get(f"repos/{repo}/issues?state=all&sort=created&direction=desc&per_page=100")
        self.store.insert("github_issue_events", new_issue_events(items))

    def _entries(self, where: str, params: tuple, limit: int) -> list[Entry]:
        events = self.store.select(
            IssueEvent,
            f"SELECT * FROM github_issue_events WHERE {where} ORDER BY published DESC, id DESC LIMIT ?",
            (*params, limit),
        )
        return [e.entry() for e in events]

    def entries(self, repo: str, number: int, limit: int) -> list[Entry]:
        """Everything on one issue, newest first."""
        return self._entries("lower(repo)=lower(?) AND number=?", (repo, number), limit)

    def new_issue_entries(self, repo: str, limit: int) -> list[Entry]:
        """The opening of each issue in a repo, newest first."""
        return self._entries("lower(repo)=lower(?) AND type='issue' AND state='opened'", (repo,), limit)
