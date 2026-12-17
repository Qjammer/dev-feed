"""The Bitbucket feeds: what each one refreshes, which stored entries it shows, and its title."""

from dev_feed.atom import ID_PREFIX, Entry, build_feed
from dev_feed.bitbucket.api import URL, Bitbucket
from dev_feed.bitbucket.branch import BitbucketBranches
from dev_feed.bitbucket.ci import BitbucketCi
from dev_feed.bitbucket.pr import BitbucketPrs
from dev_feed.config import settings
from dev_feed.feeds import Feeds
from dev_feed.store import Store


def _feed_id(repo: str, *parts: str | int) -> str:
    return f"{ID_PREFIX}feed/bitbucket/{repo.lower()}/" + "/".join(map(str, parts))


def _name(repo: str) -> str:
    return repo.split("/")[-1]


class BitbucketService:
    def __init__(self, bitbucket: Bitbucket, store: Store, feeds: Feeds) -> None:
        self.store = store
        self.feeds = feeds
        self.prs = BitbucketPrs(bitbucket, store)
        self.branches = BitbucketBranches(bitbucket, store)
        self.ci = BitbucketCi(bitbucket, store)

    def pr(self, repo: str, number: int) -> bytes:
        """Everything on one PR."""

        def render(entries: list[Entry]) -> bytes:
            title = f"{_name(repo)}#{number}: {entries[0].subject_title}" if entries else repo
            return build_feed(_feed_id(repo, number), title, entries[0].subject_url if entries else URL + repo, entries)

        return self.feeds.serve(
            "bitbucket",
            ("pr", repo.lower(), number),
            lambda: self.prs.refresh_pr(repo, number),
            lambda: self.prs.entries(repo, number, settings.feed_max),
            render,
        )

    def new_prs(self, repo: str) -> bytes:
        """The opening of each new PR in a repo."""
        return self.feeds.serve(
            "bitbucket",
            ("new_prs", repo.lower()),
            lambda: self.prs.refresh_new_prs(repo),
            lambda: self.prs.new_pr_entries(repo, settings.new_feed_max),
            lambda entries: build_feed(_feed_id(repo, "pr", "new"), f"New PRs in {repo}", URL + repo, entries),
        )

    def new_reviewers(self, repo: str) -> bytes:
        """Each reviewer added to any PR of a repo."""
        return self.feeds.serve(
            "bitbucket",
            ("new_reviewers", repo.lower()),
            lambda: self.prs.refresh_new_reviewers(repo),
            lambda: self.prs.new_reviewer_entries(repo, settings.new_feed_max),
            lambda entries: build_feed(
                _feed_id(repo, "pr-reviewers", "new"), f"Review requests in {repo}", URL + repo, entries
            ),
        )

    def branch(self, repo: str, branch: str) -> bytes:
        """Each move of a branch seen between refreshes."""

        return self.feeds.serve(
            "bitbucket",
            ("branch", repo.lower(), branch),
            lambda: self.branches.refresh_branch(repo, branch),
            lambda: self.branches.entries(repo, branch, settings.feed_max),
            lambda entries: build_feed(
                _feed_id(repo, "branch", branch), f"{_name(repo)}@{branch}", f"{URL}{repo}/branch/{branch}", entries
            ),
        )

    def new_runs(self, repo: str) -> bytes:
        """The start of each pipeline in a repo."""
        return self.feeds.serve(
            "bitbucket",
            ("new_runs", repo.lower()),
            lambda: self.ci.refresh_new_runs(repo),
            lambda: self.ci.new_run_entries(repo, settings.new_feed_max),
            lambda entries: build_feed(
                _feed_id(repo, "pipelines", "new"), f"New CI runs in {repo}", f"{URL}{repo}/pipelines", entries
            ),
        )

    def run(self, repo: str, number: int) -> bytes:
        """One pipeline's progress."""

        def render(entries: list[Entry]) -> bytes:
            title = f"{_name(repo)} {entries[0].subject_title}" if entries else f"{repo} run {number}"
            return build_feed(
                _feed_id(repo, "run", number), title, entries[0].subject_url if entries else URL + repo, entries
            )

        return self.feeds.serve(
            "bitbucket",
            ("run", repo.lower(), number),
            lambda: self.ci.refresh_run(repo, number),
            lambda: self.ci.entries(repo, number, settings.feed_max),
            render,
        )
