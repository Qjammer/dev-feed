"""GitHub PR feeds: a PR's activity, and a repo's new PRs and review requests."""

from dataclasses import dataclass, field
from datetime import timedelta

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.config import settings
from dev_feed.formats import iso, now_iso
from dev_feed.github.api import URL, GitHub, parse_time
from dev_feed.github.branch import GitHubBranches, Push
from dev_feed.store import Store

FAILED_CONCLUSIONS = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}
REVIEW_VERBS = {
    "approved": "approved",
    "changes_requested": "requested changes",
    "commented": "reviewed",
    "dismissed": "reviewed (dismissed)",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS github_prs (
    repo TEXT NOT NULL, number INTEGER NOT NULL, updated_at TEXT NOT NULL, ci_state TEXT NOT NULL,
    refreshed_at TEXT NOT NULL,
    PRIMARY KEY (repo, number)
);
CREATE TABLE IF NOT EXISTS github_pr_events (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, pr_title TEXT NOT NULL, pr_url TEXT NOT NULL,
    type TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL, author_name TEXT NOT NULL, published TEXT NOT NULL,
    url TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, path TEXT NOT NULL, line INTEGER,
    reviewer TEXT NOT NULL, sha TEXT NOT NULL, before TEXT NOT NULL, commits TEXT NOT NULL, removed TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS github_pr_events_pr ON github_pr_events (repo, number);
CREATE INDEX IF NOT EXISTS github_pr_events_kind ON github_pr_events (repo, type, state);
"""


@dataclass(frozen=True)
class Pr:
    """A PR as GitHub answers for it."""

    repo: str  # as GitHub spells it
    number: int
    title: str
    url: str
    author: str
    state: str  # open, merged, closed
    updated_at: str
    head_sha: str = ""

    @property
    def label(self) -> str:
        return f"{self.repo.split('/')[-1]}#{self.number}"


@dataclass(frozen=True)
class PrRefresh:
    """What a PR's previous refresh saw."""

    repo: str
    number: int
    # Comments, reviews, pushes and state changes all move it; CI results don't.
    updated_at: str
    ci_state: str  # "<head sha>:<result>"
    # When the PR's activity was last read.
    refreshed_at: str


@dataclass(frozen=True)
class PrEvent:
    """An entry of a PR's feed."""

    id: str
    repo: str
    number: int
    pr_title: str
    pr_url: str
    type: str  # pr, comment, inline_comment, review, reviewer, push, ci
    state: str
    author: str  # GitHub login
    author_name: str
    published: str
    url: str
    title: str
    content: str = ""
    # An inline comment's file and line.
    path: str = ""
    line: int | None = None
    reviewer: str = ""
    # A push's or a CI result's commit; a push's previous head and the commits it added and removed.
    sha: str = ""
    before: str = ""
    commits: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    def entry(self) -> Entry:
        terms = ["host:github", f"repo:{URL}{self.repo}", f"pr:{self.pr_url}", f"type:{self.type}"]
        terms += [f"state:{self.state}"] if self.state else []
        terms += [f"author:{self.author}"] if self.author else []
        terms += [f"reviewer:{self.reviewer}"] if self.reviewer else []
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author_name or self.author,
            url=self.url,
            subject_title=self.pr_title,
            subject_url=self.pr_url,
            content=self.content,
            terms=terms,
            attributes={
                "host": "github",
                "repo": self.repo,
                "pr": self.number,
                "type": self.type,
                "state": self.state,
                "author": self.author,
                "author-name": self.author_name,
                "path": self.path,
                "line": self.line,
                "sha": self.sha,
                "before": self.before,
                "commits": " ".join(self.commits),
                "removed": " ".join(self.removed),
                "force": "true" if self.type == "push" and self.state == "forced" else None,
                "reviewer": self.reviewer,
            },
        )


def pr_from_search_item(item: dict) -> Pr:
    repo = item["repository_url"].split("/repos/", 1)[1]
    state = "open" if item["state"] == "open" else "merged" if item["pull_request"].get("merged_at") else "closed"
    return Pr(repo, item["number"], item["title"], item["html_url"], item["user"]["login"], state, item["updated_at"])


def pr_from_pull(pull: dict) -> Pr:
    state = "open" if pull["state"] == "open" else "merged" if pull.get("merged_at") else "closed"
    return Pr(
        repo=pull["base"]["repo"]["full_name"],
        number=pull["number"],
        title=pull["title"],
        url=pull["html_url"],
        author=pull["user"]["login"],
        state=state,
        updated_at=pull["updated_at"],
        head_sha=pull["head"]["sha"],
    )


def _event(
    pr: Pr,
    type_: str,
    key: str | int,
    published: str,
    login: str,
    url: str | None,
    verb: str,
    *,
    content: str = "",
    state: str = "",
    path: str = "",
    line: int | None = None,
    reviewer: str = "",
) -> PrEvent:
    return PrEvent(
        id=f"{ID_PREFIX}github/{pr.repo}/{pr.number}/{type_}/{key}",
        repo=pr.repo,
        number=pr.number,
        pr_title=pr.title,
        pr_url=pr.url,
        type=type_,
        state=state,
        author=login,
        author_name=login,
        published=iso(published),
        url=url or pr.url,
        title=f"[{pr.label}] {login} {verb}",
        content=content,
        path=path,
        line=line,
        reviewer=reviewer,
    )


def opened_event(pr: Pr, pull: dict) -> PrEvent:
    return _event(
        pr,
        "pr",
        f"opened/{pr.number}",
        pull["created_at"],
        pr.author,
        pr.url,
        f'opened "{pr.title}"',
        state="opened",
        content=pull.get("body") or "",
    )


def new_pr_events(pulls: list[dict]) -> list[PrEvent]:
    """The openings of the PRs in a `pulls` listing (for a repo's /pr/new feed)."""
    return [opened_event(pr_from_pull(pull), pull) for pull in pulls]


def reviewer_event(pr: Pr, item: dict) -> PrEvent:
    """A `review_requested` / `review_request_removed` event, from a PR's timeline or the repo's issue events."""
    state = "added" if item["event"] == "review_requested" else "removed"
    login = (item.get("review_requester") or item["actor"])["login"]
    if item.get("requested_reviewer"):
        reviewer = item["requested_reviewer"]["login"]
    else:
        reviewer = f"{pr.repo.split('/')[0]}/{item['requested_team']['slug']}"
    verb = f"requested a review from {reviewer}" if state == "added" else f"removed {reviewer} from the reviewers"
    return _event(
        pr, "reviewer", f"{state}/{item['id']}", item["created_at"], login, pr.url, verb, state=state, reviewer=reviewer
    )


def repo_reviewer_events(issue_events: list[dict]) -> list[PrEvent]:
    """Review requests on any PR of a repo, from its issue events (same ids as in each PR's timeline)."""
    return [
        reviewer_event(pr_from_search_item(item["issue"]), item)
        for item in issue_events
        if item["event"] in ("review_requested", "review_request_removed") and "pull_request" in item["issue"]
    ]


def timeline_events(pr: Pr, timeline: list[dict]) -> list[PrEvent]:
    # A merged PR can't be reopened, so every `closed` from the merge on is the merge's own close (often 1s later).
    merged_at = min((e["created_at"] for e in timeline if e.get("event") == "merged"), default=None)
    events = []
    for item in timeline:
        kind = item.get("event")
        if kind == "commented":
            events.append(
                _event(
                    pr,
                    "comment",
                    item["id"],
                    item["created_at"],
                    item["user"]["login"],
                    item["html_url"],
                    "commented",
                    content=item.get("body") or "",
                )
            )
        elif kind == "reviewed":
            state = item.get("state", "")
            body = item.get("body") or ""
            if state not in REVIEW_VERBS or (state == "commented" and not body.strip()):
                continue  # pending reviews, and reviews that only wrap inline comments
            events.append(
                _event(
                    pr,
                    "review",
                    item["id"],
                    item["submitted_at"],
                    item["user"]["login"],
                    item.get("html_url"),
                    REVIEW_VERBS[state],
                    content=body,
                    state=state,
                )
            )
        elif kind in ("review_requested", "review_request_removed"):
            events.append(reviewer_event(pr, item))
        elif kind in ("merged", "closed", "reopened"):
            if kind == "closed" and merged_at and item["created_at"] >= merged_at:
                continue
            events.append(
                _event(
                    pr,
                    "pr",
                    f"{kind}/{item['id']}",
                    item["created_at"],
                    item["actor"]["login"],
                    pr.url,
                    kind,
                    state=kind,
                )
            )
    return events


def review_comment_events(pr: Pr, comments: list[dict]) -> list[PrEvent]:
    events = []
    for comment in comments:
        line = comment.get("line") or comment.get("original_line")
        path = comment.get("path") or ""
        where = f"{path.rsplit('/', 1)[-1]}:{line}" if line else path.rsplit("/", 1)[-1]
        events.append(
            _event(
                pr,
                "inline_comment",
                comment["id"],
                comment["created_at"],
                comment["user"]["login"],
                comment["html_url"],
                f"commented on {where}",
                content=comment.get("body") or "",
                path=path,
                line=line,
            )
        )
    return events


def push_event(pr: Pr, pushed: Push) -> PrEvent:
    """A push to the PR's source branch."""
    return PrEvent(
        id=f"{ID_PREFIX}github/{pr.repo}/{pr.number}/push/{pushed.activity_id}",
        repo=pr.repo,
        number=pr.number,
        pr_title=pr.title,
        pr_url=pr.url,
        type="push",
        state=pushed.state,
        author=pushed.author,
        author_name=pushed.author,
        published=pushed.published,
        url=pushed.url,
        title=f"[{pr.label}] {pushed.author} {pushed.verb}",
        content=pushed.content,
        sha=pushed.after,
        before=pushed.before,
        commits=[c.sha for c in pushed.added],
        removed=[c.sha for c in pushed.removed],
    )


def ci_result(check_runs: list[dict]) -> str:
    if not check_runs:
        return ""
    if any(r["status"] != "completed" for r in check_runs):
        return "pending"
    if any(r["conclusion"] in FAILED_CONCLUSIONS for r in check_runs):
        return "failed"
    return "succeeded"


def ci_event(pr: Pr, check_runs: list[dict], previous: str) -> tuple[str, PrEvent | None]:
    """Return the new CI state (`<sha>:<result>`) and an entry when the head reached a new final result."""
    result = ci_result(check_runs)
    if not result:
        return "", None
    state = f"{pr.head_sha}:{result}"
    if result == "pending" or state == previous:
        return state, None
    failed = [r for r in check_runs if r["conclusion"] in FAILED_CONCLUSIONS]
    marker = max(r["id"] for r in check_runs)
    event = PrEvent(
        id=f"{ID_PREFIX}github/{pr.repo}/{pr.number}/ci/{pr.head_sha}/{result}/{marker}",
        repo=pr.repo,
        number=pr.number,
        pr_title=pr.title,
        pr_url=pr.url,
        type="ci",
        state=result,
        author="github-actions",
        author_name="CI",
        published=iso(max(r["completed_at"] for r in check_runs)),
        url=failed[0]["html_url"] if failed else f"{pr.url}/checks",
        title=f"[{pr.label}] CI {result} on {pr.head_sha[:7]}",
        content="\n".join(f"{r['name']}: {r['conclusion']}" for r in sorted(check_runs, key=lambda r: r["name"])),
        sha=pr.head_sha,
    )
    return state, event


class GitHubPrs:
    def __init__(self, github: GitHub, store: Store) -> None:
        self.github = github
        self.store = store
        self.branches = GitHubBranches(github, store)
        store.create_tables(SCHEMA, dated=["github_pr_events"])

    def refresh_pr(self, repo: str, number: int) -> None:
        pull = self.github.get(f"repos/{repo}/pulls/{number}")
        pr = pr_from_pull(pull)  # the repo as GitHub spells it
        found = self.store.select(PrRefresh, "SELECT * FROM github_prs WHERE repo=? AND number=?", (pr.repo, pr.number))
        stored = found[0] if found else None
        events, refreshed_at = [], stored.refreshed_at if stored else ""
        if not stored or stored.updated_at != pr.updated_at:
            events = self._activity_events(pr, pull, stored)
            refreshed_at = now_iso()
        ci_state = stored.ci_state if stored else ""
        if pr.state == "open" and pr.head_sha:
            runs = self.github.get(f"repos/{pr.repo}/commits/{pr.head_sha}/check-runs?per_page=100")["check_runs"]
            ci_state, ci = ci_event(pr, runs, ci_state)
            events += [ci] if ci else []
        with self.store.transaction():
            self.store.insert("github_pr_events", events)
            self.store.save("github_prs", PrRefresh(pr.repo, pr.number, pr.updated_at, ci_state, refreshed_at))

    def _activity_events(self, pr: Pr, pull: dict, stored: PrRefresh | None) -> list[PrEvent]:
        # Comments and pushes from before the previous refresh were already seen (less a margin for clock skew).
        margin = timedelta(minutes=settings.comments_margin_minutes)
        since = parse_time(stored.refreshed_at) - margin if stored else None
        timeline = self.github.get_all(f"repos/{pr.repo}/issues/{pr.number}/timeline?per_page=100")
        comments_path = f"repos/{pr.repo}/pulls/{pr.number}/comments?per_page=100"
        if since:
            comments_path += f"&since={since.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        comments = self.github.get_all(comments_path)
        events = [opened_event(pr, pull), *timeline_events(pr, timeline), *review_comment_events(pr, comments)]
        # Pushes to the source branch, from its activity (a push moves the PR's updated_at, so this runs after one).
        head_repo = (pull["head"].get("repo") or {}).get("full_name")
        if head_repo:

            def seen(item: dict) -> bool:
                event_id = f"{ID_PREFIX}github/{pr.repo}/{pr.number}/push/{item['id']}"
                return self.store.exists("SELECT 1 FROM github_pr_events WHERE id=?", (event_id,))

            pushes = self.branches.pushes(
                head_repo, pull["head"]["ref"], seen, kinds={"push", "force_push"}, since=since
            )[1]
            events += [push_event(pr, p) for p in pushes]
        return events

    def refresh_new_prs(self, repo: str) -> None:
        pulls = self.github.get(f"repos/{repo}/pulls?state=all&sort=created&direction=desc&per_page=30")
        self.store.insert("github_pr_events", new_pr_events(pulls))

    def refresh_new_reviewers(self, repo: str) -> None:
        issue_events = self.github.get(f"repos/{repo}/issues/events?per_page=100")
        self.store.insert("github_pr_events", repo_reviewer_events(issue_events))

    def _entries(self, where: str, params: tuple, limit: int) -> list[Entry]:
        events = self.store.select(
            PrEvent,
            f"SELECT * FROM github_pr_events WHERE {where} ORDER BY published DESC, id DESC LIMIT ?",
            (*params, limit),
        )
        return [e.entry() for e in events]

    def entries(self, repo: str, number: int, limit: int) -> list[Entry]:
        """Everything on one PR, newest first."""
        return self._entries("lower(repo)=lower(?) AND number=?", (repo, number), limit)

    def new_pr_entries(self, repo: str, limit: int) -> list[Entry]:
        """The opening of each PR in a repo, newest first."""
        return self._entries("lower(repo)=lower(?) AND type='pr' AND state='opened'", (repo,), limit)

    def new_reviewer_entries(self, repo: str, limit: int) -> list[Entry]:
        """Each reviewer requested on any PR of a repo, newest first."""
        return self._entries("lower(repo)=lower(?) AND type='reviewer' AND state='added'", (repo,), limit)
