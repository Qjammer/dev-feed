"""The GitHub feeds: what each one refreshes, which stored entries it shows, and its title."""

from dev_feed.atom import ID_PREFIX, Entry, build_feed
from dev_feed.config import settings
from dev_feed.feeds import Feeds
from dev_feed.github.api import URL, GitHub
from dev_feed.github.branch import GitHubBranches
from dev_feed.github.ci import GitHubCi
from dev_feed.github.issue import GitHubIssues
from dev_feed.github.pr import GitHubPrs
from dev_feed.store import Store


def _feed_id(repo: str, *parts: str | int) -> str:
    return f"{ID_PREFIX}feed/github/{repo.lower()}/" + "/".join(map(str, parts))


def _name(repo: str) -> str:
    return repo.split("/")[-1]


class GitHubService:
    def __init__(self, github: GitHub, store: Store, feeds: Feeds) -> None:
        self.store = store
        self.feeds = feeds
        self.prs = GitHubPrs(github, store)
        self.branches = GitHubBranches(github, store)
        self.ci = GitHubCi(github, store)
        self.issues = GitHubIssues(github, store)

    def pr(self, repo: str, number: int) -> bytes:
        """Everything on one PR."""

        def render(entries: list[Entry]) -> bytes:
            title = f"{_name(repo)}#{number}: {entries[0].subject_title}" if entries else repo
            return build_feed(_feed_id(repo, number), title, entries[0].subject_url if entries else URL + repo, entries)

        return self.feeds.serve(
            "github",
            ("pr", repo.lower(), number),
            lambda: self.prs.refresh_pr(repo, number),
            lambda: self.prs.entries(repo, number, settings.feed_max),
            render,
        )

    def new_prs(self, repo: str) -> bytes:
        """The opening of each new PR in a repo."""
        return self.feeds.serve(
            "github",
            ("new_prs", repo.lower()),
            lambda: self.prs.refresh_new_prs(repo),
            lambda: self.prs.new_pr_entries(repo, settings.new_feed_max),
            lambda entries: build_feed(_feed_id(repo, "pr", "new"), f"New PRs in {repo}", URL + repo, entries),
        )

    def new_reviewers(self, repo: str) -> bytes:
        """Each reviewer requested on any PR of a repo."""
        return self.feeds.serve(
            "github",
            ("new_reviewers", repo.lower()),
            lambda: self.prs.refresh_new_reviewers(repo),
            lambda: self.prs.new_reviewer_entries(repo, settings.new_feed_max),
            lambda entries: build_feed(
                _feed_id(repo, "pr-reviewers", "new"), f"Review requests in {repo}", URL + repo, entries
            ),
        )

    def issue(self, repo: str, number: int) -> bytes:
        """Everything on one issue."""

        def render(entries: list[Entry]) -> bytes:
            title = f"{_name(repo)}#{number}: {entries[0].subject_title}" if entries else repo
            return build_feed(
                _feed_id(repo, "issues", number), title, entries[0].subject_url if entries else URL + repo, entries
            )

        return self.feeds.serve(
            "github",
            ("issue", repo.lower(), number),
            lambda: self.issues.refresh_issue(repo, number),
            lambda: self.issues.entries(repo, number, settings.feed_max),
            render,
        )

    def new_issues(self, repo: str) -> bytes:
        """The opening of each new issue in a repo."""
        return self.feeds.serve(
            "github",
            ("new_issues", repo.lower()),
            lambda: self.issues.refresh_new_issues(repo),
            lambda: self.issues.new_issue_entries(repo, settings.new_feed_max),
            lambda entries: build_feed(
                _feed_id(repo, "issues", "new"), f"New issues in {repo}", f"{URL}{repo}/issues", entries
            ),
        )

    def branch(self, repo: str, branch: str) -> bytes:
        """Each update of a branch."""

        return self.feeds.serve(
            "github",
            ("branch", repo.lower(), branch),
            lambda: self.branches.refresh_branch(repo, branch),
            lambda: self.branches.entries(repo, branch, settings.feed_max),
            lambda entries: build_feed(
                _feed_id(repo, "branch", branch), f"{_name(repo)}@{branch}", f"{URL}{repo}/tree/{branch}", entries
            ),
        )

    def new_runs(self, repo: str) -> bytes:
        """The start of each workflow run in a repo."""
        return self.feeds.serve(
            "github",
            ("new_runs", repo.lower()),
            lambda: self.ci.refresh_new_runs(repo),
            lambda: self.ci.new_run_entries(repo, settings.new_feed_max),
            lambda entries: build_feed(
                _feed_id(repo, "actions", "new"), f"New CI runs in {repo}", f"{URL}{repo}/actions", entries
            ),
        )

    def run(self, repo: str, run_id: int) -> bytes:
        """One workflow run's progress."""

        def render(entries: list[Entry]) -> bytes:
            title = f"{_name(repo)} {entries[0].subject_title}" if entries else f"{repo} run {run_id}"
            return build_feed(
                _feed_id(repo, "run", run_id), title, entries[0].subject_url if entries else URL + repo, entries
            )

        return self.feeds.serve(
            "github",
            ("run", repo.lower(), run_id),
            lambda: self.ci.refresh_run(repo, run_id),
            lambda: self.ci.entries(repo, run_id, settings.feed_max),
            render,
        )
