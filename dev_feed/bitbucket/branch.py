"""Bitbucket branch feeds: one entry per move of a branch, with the commits it added and removed.

Bitbucket keeps no push history, only a branch's current head: a move is seen between two refreshes (several pushes in
between become one), without the pusher, and the feed starts at its first request."""

from dataclasses import dataclass

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.bitbucket.api import URL, Bitbucket, quote_ref
from dev_feed.cli import CliError
from dev_feed.formats import first_line, now_iso
from dev_feed.store import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS bitbucket_branches (
    repo TEXT NOT NULL, branch TEXT NOT NULL, head TEXT NOT NULL, refreshed_at TEXT NOT NULL,
    PRIMARY KEY (repo, branch)
);
CREATE TABLE IF NOT EXISTS bitbucket_pushes (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, branch TEXT NOT NULL, state TEXT NOT NULL, published TEXT NOT NULL,
    title TEXT NOT NULL, content TEXT NOT NULL, sha TEXT NOT NULL, before TEXT NOT NULL, commits TEXT NOT NULL,
    removed TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bitbucket_pushes_branch ON bitbucket_pushes (repo, branch);
"""


@dataclass(frozen=True)
class Commit:
    sha: str
    message: str
    author_name: str


@dataclass(frozen=True)
class BranchHead:
    """The head a branch had at its previous refresh."""

    repo: str
    branch: str
    head: str
    refreshed_at: str


@dataclass(frozen=True)
class BranchPush:
    """An entry of a branch's feed: the branch moved from `before` to `sha` between two refreshes."""

    id: str
    repo: str
    branch: str
    state: str  # pushed, forced
    published: str  # when the move was seen
    title: str
    content: str
    sha: str
    before: str
    commits: list[str]
    removed: list[str]

    @property
    def branch_url(self) -> str:
        return f"{URL}{self.repo}/branch/{self.branch}"

    def entry(self) -> Entry:
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name="",
            url=f"{URL}{self.repo}/commits/{self.sha}",
            subject_title=self.branch,
            subject_url=self.branch_url,
            content=self.content,
            terms=[
                "host:bitbucket",
                f"repo:{URL}{self.repo}",
                f"branch:{self.branch_url}",
                "type:push",
                f"state:{self.state}",
            ],
            attributes={
                "host": "bitbucket",
                "repo": self.repo,
                "branch": self.branch,
                "type": "push",
                "state": self.state,
                "sha": self.sha,
                "before": self.before,
                "commits": " ".join(self.commits),
                "removed": " ".join(self.removed),
                "force": "true" if self.state == "forced" else None,
            },
        )


def commit(item: dict) -> Commit:
    author = item["author"]
    user = author.get("user") or {}
    name = user.get("display_name") or author.get("raw", "").split("<")[0].strip()
    return Commit(item["hash"], item.get("message") or "", name)


def _plural(n: int) -> str:
    return f"{n} commit" if n == 1 else f"{n} commits"


def _content(added: list[Commit], removed: list[Commit]) -> str:
    lines = []
    for heading, sign, commits in (("Added:", "+", added), ("Removed:", "-", removed)):
        if commits:
            lines.append(heading)
            lines += [f"{sign} {c.sha[:7]} {first_line(c.message)} ({c.author_name})" for c in commits]
    return "\n".join(lines)


def push(
    repo: str, branch: str, before: str, after: str, added: list[Commit], removed: list[Commit], seen_at: str
) -> BranchPush:
    """A move of `branch` from `before` to `after`, seen at `seen_at`."""
    forced = bool(removed)
    verb = (
        f"force-pushed: {_plural(len(added))} added, {len(removed)} removed"
        if forced
        else f"pushed {_plural(len(added))}"
    )
    return BranchPush(
        id=f"{ID_PREFIX}bitbucket/{repo}/0/push/{branch}/{before[:12]}..{after[:12]}",
        repo=repo,
        branch=branch,
        state="forced" if forced else "pushed",
        published=seen_at,
        title=f"[{repo.split('/')[-1]}@{branch}] {verb}",
        content=_content(added, removed),
        sha=after,
        before=before,
        commits=[c.sha for c in added],
        removed=[c.sha for c in removed],
    )


class BitbucketBranches:
    def __init__(self, bitbucket: Bitbucket, store: Store) -> None:
        self.bitbucket = bitbucket
        self.store = store
        store.create_tables(SCHEMA, dated=["bitbucket_pushes"])

    def refresh_branch(self, repo: str, branch: str) -> None:
        """Compare the branch's head with the one seen at the previous refresh."""
        ref = self.bitbucket.get(
            f"/repositories/{repo}/refs/branches/{quote_ref(branch)}", "fields=target.hash,target.repository.full_name"
        )
        head, repo = ref["target"]["hash"], ref["target"]["repository"]["full_name"]
        stored = self.store.select(
            BranchHead, "SELECT * FROM bitbucket_branches WHERE lower(repo)=lower(?) AND branch=?", (repo, branch)
        )
        pushes = []
        if stored and stored[0].head != head:
            previous = stored[0].head
            added = self._commits_between(repo, head, previous)
            try:
                removed = self._commits_between(repo, previous, head)
            except CliError as error:
                if not error.not_found:
                    raise
                removed = []  # the previous head no longer exists; what it held can't be listed
            pushes.append(push(repo, branch, previous, head, added, removed, now_iso()))
        with self.store.transaction():
            self.store.insert("bitbucket_pushes", pushes)
            self.store.save("bitbucket_branches", BranchHead(repo, branch, head, now_iso()))

    def entries(self, repo: str, branch: str, limit: int) -> list[Entry]:
        """Each move of a branch, newest first."""
        pushes = self.store.select(
            BranchPush,
            "SELECT * FROM bitbucket_pushes WHERE lower(repo)=lower(?) AND branch=? "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (repo, branch, limit),
        )
        return [p.entry() for p in pushes]

    def _commits_between(self, repo: str, head: str, exclude: str) -> list[Commit]:
        """The commits on `head` that aren't on `exclude`, oldest first."""
        commits = self.bitbucket.get_all(
            f"/repositories/{repo}/commits/{head}",
            "pagelen=50",
            f"exclude={exclude}",
            "fields=values.hash,values.message,values.author.raw,values.author.user.display_name,next",
        )
        return [commit(c) for c in reversed(commits)]
