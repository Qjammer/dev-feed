"""The Bitbucket feeds' endpoints: each at the URL of what it follows on bitbucket.org, behind the server's address."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from dev_feed.bitbucket.service import BitbucketService
from dev_feed.http import FEED_RESPONSES, AtomResponse, Branch, IfNoneMatch, Name, Number, atom, branch_name, repo_path

router = APIRouter(
    prefix="/bitbucket.org", tags=["Bitbucket"], default_response_class=AtomResponse, responses=FEED_RESPONSES
)


def _service(request: Request) -> BitbucketService:
    return request.app.state.services.bitbucket


Feeds = Annotated[BitbucketService, Depends(_service)]


@router.get("/{owner}/{repo}/pull-requests/{number}", summary="One PR")
def pr(owner: Name, repo: Name, number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """Everything on the PR: its opening, comments, inline comments, approvals and change requests, reviewers added
    and removed (their author is the PR's: Bitbucket doesn't say who changed them), pushes with their commits, CI
    results on its head, merge, decline and reopen."""
    return atom(feeds.pr(repo_path(owner, repo), number), if_none_match)


@router.get("/{owner}/{repo}/pr/new", summary="New PRs in a repository")
def new_prs(owner: Name, repo: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The opening of each PR in the repository, newest first."""
    return atom(feeds.new_prs(repo_path(owner, repo)), if_none_match)


@router.get("/{owner}/{repo}/pr-reviewers/new", summary="New review requests in a repository")
def new_reviewers(owner: Name, repo: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """Each reviewer added to any PR of the repository, with a `reviewer:` term (the user's uuid)."""
    return atom(feeds.new_reviewers(repo_path(owner, repo)), if_none_match)


@router.get("/{owner}/{repo}/branch/{branch:path}", summary="One branch")
def branch(owner: Name, repo: Name, branch: Branch, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """One entry per move of the branch seen between two refreshes, with the commits added and removed. Bitbucket keeps
    no push history: several pushes between refreshes are one entry, there's no pusher, and the feed starts at its
    first request."""
    return atom(feeds.branch(repo_path(owner, repo), branch_name(branch)), if_none_match)


@router.get("/{owner}/{repo}/pipelines/new", summary="New pipelines in a repository")
def new_runs(owner: Name, repo: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The start of each pipeline in the repository, with its selector (as the workflow), branch, commit and trigger."""
    return atom(feeds.new_runs(repo_path(owner, repo)), if_none_match)


@router.get("/{owner}/{repo}/pipelines/results/{number}", summary="One pipeline")
def run(owner: Name, repo: Name, number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The pipeline's start, each step finishing (with a `job:` term), a pause at manual steps (such as a production
    deploy waiting to be started), and its result."""
    return atom(feeds.run(repo_path(owner, repo), number), if_none_match)
