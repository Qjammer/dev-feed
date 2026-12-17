"""GitHub branch feeds: one entry per update of a branch, with the commits it added and removed.

GitHub lists each update of a branch (push, force push, PR merge, creation, deletion) with who made it, in the
repository activity. A PR's feed takes the pushes to its source branch from here too (`GitHubBranches.pushes`)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.formats import first_line, iso
from dev_feed.github.api import URL, GitHub, parse_time, quote_ref
from dev_feed.store import Store

ZERO = "0" * 40
ACTIVITY_STATES = {
    "push": "pushed",
    "force_push": "forced",
    "pr_merge": "merged",
    "merge_queue_merge": "merged",
    "branch_creation": "created",
    "branch_deletion": "deleted",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS github_pushes (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, branch TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL,
    published TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, sha TEXT NOT NULL,
    before TEXT NOT NULL, commits TEXT NOT NULL, removed TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS github_pushes_branch ON github_pushes (repo, branch);
"""


@dataclass(frozen=True)
class Commit:
    sha: str
    message: str
    author_name: str


@dataclass(frozen=True)
class Push:
    """One update of a branch, as GitHub's repository activity lists it, with the commits it added and removed."""

    activity_id: int
    state: str  # pushed, forced, merged, created, deleted
    author: str  # the pusher's login
    published: str
    before: str
    after: str
    url: str  # the comparison of before and after (the branch, when one of them doesn't exist)
    added: list[Commit]
    removed: list[Commit]

    @property
    def verb(self) -> str:
        if self.state == "forced":
            return f"force-pushed: {_plural(len(self.added))} added, {len(self.removed)} removed"
        if self.state == "created":
            return "created the branch"
        if self.state == "deleted":
            return "deleted the branch"
        return f"{self.state} {_plural(len(self.added))}"

    @property
    def content(self) -> str:
        lines = []
        for heading, sign, commits in (("Added:", "+", self.added), ("Removed:", "-", self.removed)):
            if commits:
                lines.append(heading)
                lines += [f"{sign} {c.sha[:7]} {first_line(c.message)} ({c.author_name})" for c in commits]
        return "\n".join(lines)


def _plural(n: int) -> str:
    return f"{n} commit" if n == 1 else f"{n} commits"


def branch_url(repo: str, branch: str) -> str:
    return f"{URL}{repo}/tree/{branch}"


def commit(item: dict) -> Commit:
    login = (item.get("author") or {}).get("login")
    return Commit(item["sha"], item["commit"]["message"], login or item["commit"]["author"]["name"])


def push(repo: str, branch: str, activity: dict, added: list[Commit], removed: list[Commit]) -> Push:
    before, after = activity["before"], activity["after"]
    compared = ZERO not in (before, after)
    return Push(
        activity_id=activity["id"],
        state=ACTIVITY_STATES.get(activity["activity_type"], "pushed"),
        author=(activity.get("actor") or {}).get("login", ""),
        published=iso(activity["timestamp"]),
        before=before,
        after=after,
        url=f"{URL}{repo}/compare/{before[:12]}...{after[:12]}" if compared else branch_url(repo, branch),
        added=added,
        removed=removed,
    )


@dataclass(frozen=True)
class BranchPush:
    """An entry of a branch's feed."""

    id: str
    repo: str
    branch: str
    state: str
    author: str
    published: str
    url: str
    title: str
    content: str
    sha: str
    before: str
    commits: list[str]
    removed: list[str]

    @property
    def branch_url(self) -> str:
        return branch_url(self.repo, self.branch)

    def entry(self) -> Entry:
        terms = [
            "host:github",
            f"repo:{URL}{self.repo}",
            f"branch:{self.branch_url}",
            "type:push",
            f"state:{self.state}",
        ]
        terms += [f"author:{self.author}"] if self.author else []
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author,
            url=self.url,
            subject_title=self.branch,
            subject_url=self.branch_url,
            content=self.content,
            terms=terms,
            attributes={
                "host": "github",
                "repo": self.repo,
                "branch": self.branch,
                "type": "push",
                "state": self.state,
                "author": self.author,
                "author-name": self.author,
                "sha": self.sha,
                "before": self.before,
                "commits": " ".join(self.commits),
                "removed": " ".join(self.removed),
                "force": "true" if self.state == "forced" else None,
            },
        )


def branch_push(repo: str, branch: str, pushed: Push) -> BranchPush:
    return BranchPush(
        id=f"{ID_PREFIX}github/{repo}/0/push/{branch}/{pushed.activity_id}",
        repo=repo,
        branch=branch,
        state=pushed.state,
        author=pushed.author,
        published=pushed.published,
        url=pushed.url,
        title=f"[{repo.split('/')[-1]}@{branch}] {pushed.author} {pushed.verb}",
        content=pushed.content,
        sha=pushed.after,
        before=pushed.before,
        commits=[c.sha for c in pushed.added],
        removed=[c.sha for c in pushed.removed],
    )


class GitHubBranches:
    def __init__(self, github: GitHub, store: Store) -> None:
        self.github = github
        self.store = store
        store.create_tables(SCHEMA, dated=["github_pushes"])

    def refresh_branch(self, repo: str, branch: str) -> None:
        def seen(item: dict) -> bool:
            return self.store.exists(
                "SELECT 1 FROM github_pushes WHERE id=?", (f"{ID_PREFIX}github/{repo}/0/push/{branch}/{item['id']}",)
            )

        activity, pushes = self.pushes(repo, branch, seen)
        if not activity:  # also what GitHub answers for a branch that doesn't exist: make that a 404
            self.github.get(f"repos/{repo}/branches/{quote_ref(branch)}")
        self.store.insert("github_pushes", [branch_push(repo, branch, p) for p in pushes])

    def entries(self, repo: str, branch: str, limit: int) -> list[Entry]:
        """Each update of a branch, newest first."""
        pushes = self.store.select(
            BranchPush,
            "SELECT * FROM github_pushes WHERE lower(repo)=lower(?) AND branch=? "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (repo, branch, limit),
        )
        return [p.entry() for p in pushes]

    def pushes(
        self,
        repo: str,
        branch: str,
        seen: Callable[[dict], bool],
        kinds: set[str] | None = None,
        since: datetime | None = None,
    ) -> tuple[list[dict], list[Push]]:
        """The branch's latest updates, and the ones newer than the newest already `seen` (and of `kinds`, after
        `since`), with the commits they added (and removed, for a force push)."""
        activity = self.github.get(f"repos/{repo}/activity?ref=refs/heads/{quote_ref(branch)}&per_page=10")
        new = []
        for item in activity:  # newest first
            if kinds and item["activity_type"] not in kinds:
                continue
            if since and parse_time(item["timestamp"]) < since:
                break
            if seen(item):
                break  # this one and the older ones were seen at an earlier refresh
            new.append(item)
        # A feed's first request compares every push GitHub lists: in parallel, to stay well within a reader's timeout.
        with ThreadPoolExecutor(max_workers=4) as pool:
            return activity, list(pool.map(lambda item: self._push(repo, branch, item), new))

    def _push(self, repo: str, branch: str, item: dict) -> Push:
        added, removed = [], []
        if ZERO not in (item["before"], item["after"]):
            added = self._compare(repo, item["before"], item["after"])
            if item["activity_type"] == "force_push":
                removed = self._compare(repo, item["after"], item["before"])
        return push(repo, branch, item, added, removed)

    def _compare(self, repo: str, base: str, head: str) -> list[Commit]:
        """The commits on `head` that aren't on `base`, oldest first."""
        return [commit(c) for c in self.github.get(f"repos/{repo}/compare/{base}...{head}")["commits"]]
