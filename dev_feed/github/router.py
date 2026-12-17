"""The GitHub feeds' endpoints: each at the URL of what it follows on github.com, behind the server's address."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from dev_feed.github.service import GitHubService
from dev_feed.http import FEED_RESPONSES, AtomResponse, Branch, IfNoneMatch, Name, Number, atom, branch_name, repo_path

router = APIRouter(prefix="/github.com", tags=["GitHub"], default_response_class=AtomResponse, responses=FEED_RESPONSES)


def _service(request: Request) -> GitHubService:
    return request.app.state.services.github


Feeds = Annotated[GitHubService, Depends(_service)]


@router.get("/{owner}/{repo}/pull/{number}", summary="One PR")
def pr(owner: Name, repo: Name, number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """Everything on the PR: its opening, comments, inline comments, reviews, reviewers added and removed, pushes to
    its source branch (with the commits added and removed), CI results on its head, merge, close and reopen."""
    return atom(feeds.pr(repo_path(owner, repo), number), if_none_match)


@router.get("/{owner}/{repo}/pr/new", summary="New PRs in a repository")
def new_prs(owner: Name, repo: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The opening of each PR in the repository, newest first."""
    return atom(feeds.new_prs(repo_path(owner, repo)), if_none_match)


@router.get("/{owner}/{repo}/pr-reviewers/new", summary="New review requests in a repository")
def new_reviewers(owner: Name, repo: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """Each reviewer requested on any PR of the repository, at its creation or later, with a `reviewer:` term."""
    return atom(feeds.new_reviewers(repo_path(owner, repo)), if_none_match)


# Before `/issues/{number}`, which would take `new` and answer it with a 404.
@router.get("/{owner}/{repo}/issues/new", summary="New issues in a repository")
def new_issues(owner: Name, repo: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The opening of each issue in the repository, newest first (its PRs are in `/pr/new`)."""
    return atom(feeds.new_issues(repo_path(owner, repo)), if_none_match)


@router.get("/{owner}/{repo}/issues/{number}", summary="One issue")
def issue(owner: Name, repo: Name, number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """Everything on the issue: its opening, comments, labels and assignees added and removed, renames, close (with
    its reason) and reopen, and references from PRs and commits. A PR's number is a 404: its feed is `/pull/<n>`."""
    return atom(feeds.issue(repo_path(owner, repo), number), if_none_match)


@router.get("/{owner}/{repo}/tree/{branch:path}", summary="One branch")
def branch(owner: Name, repo: Name, branch: Branch, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """One entry per update of the branch: push, force push, PR merge, creation or deletion, with who did it and the
    commits it added and removed."""
    return atom(feeds.branch(repo_path(owner, repo), branch_name(branch)), if_none_match)


@router.get("/{owner}/{repo}/actions/new", summary="New workflow runs in a repository")
def new_runs(owner: Name, repo: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The start of each GitHub Actions run in the repository, with its workflow, branch, commit and trigger."""
    return atom(feeds.new_runs(repo_path(owner, repo)), if_none_match)


@router.get("/{owner}/{repo}/actions/runs/{number}", summary="One workflow run")
def run(owner: Name, repo: Name, number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The run's start, each job finishing (with a `job:` term), waiting for approval, and its result. A re-run starts
    again in the same feed."""
    return atom(feeds.run(repo_path(owner, repo), number), if_none_match)
