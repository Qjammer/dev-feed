"""The Jira feeds' endpoints: each at the URL of what it follows on the Jira site, behind the server's address."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import Response

from dev_feed.config import settings
from dev_feed.http import FEED_RESPONSES, AtomResponse, IfNoneMatch, Number, atom
from dev_feed.jira.service import JiraService

router = APIRouter(
    prefix=f"/{settings.jira.site}" if settings.jira else "",
    tags=["Jira"],
    default_response_class=AtomResponse,
    responses=FEED_RESPONSES,
)

Project = Annotated[str, Path(pattern=r"^[A-Z][A-Z0-9_]*$", description="Jira project key, e.g. ABC.")]


def _service(request: Request) -> JiraService:
    return request.app.state.services.jira


Feeds = Annotated[JiraService, Depends(_service)]


@router.get("/browse/{project}-{number:int}", summary="One issue or epic")
def issue(project: Project, number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The issue's creation, comments and each field change (with a `field:` term; `status:` for status changes). For an
    epic, also each issue added to it. An issue leaving the epic is only in that issue's own feed. An issue moved to
    another key is a 404 that names the new key."""
    return atom(feeds.issue(project, number), if_none_match)


@router.get("/browse/{project}/issue/new", summary="New issues in a project")
def new_issues(project: Project, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The creation of each issue in the project, any type, with an `issuetype:` term (`issuetype:Epic` for epics)."""
    return atom(feeds.new_issues(project), if_none_match)


@router.get("/browse/{project}/sprint/new", summary="New sprints in a project")
def new_sprints(project: Project, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The creation of each sprint on the project's boards."""
    return atom(feeds.new_sprints(project), if_none_match)


@router.get("/sprint/{number}", summary="One sprint")
def sprint(number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    """The sprint's creation, start and completion, and each issue added to it. The sprint id is the number at the end
    of its ARI, or the `sprint=` of a board URL. An issue leaving the sprint is only in that issue's own feed."""
    return atom(feeds.sprint(number), if_none_match)
