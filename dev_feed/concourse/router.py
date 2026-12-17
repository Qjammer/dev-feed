"""Concourse feeds at the paths used by its web UI."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import Response

from dev_feed.concourse.service import ConcourseService
from dev_feed.http import FEED_RESPONSES, AtomResponse, IfNoneMatch, NotAFeed, Number, atom

router = APIRouter(tags=["Concourse"], default_response_class=AtomResponse, responses=FEED_RESPONSES)

# No dot-only segments or leading option markers when used in fly arguments.
Name = Annotated[str, Path(pattern=r"^[\p{L}\p{Nd}_][\p{L}\p{Nd}_.-]*$")]
BuildName = Annotated[
    str, Path(pattern=r"^[0-9]+(?:\.[0-9]+)?$", description="Build number, including reruns (e.g. 4.1).")
]


def _service(request: Request) -> ConcourseService:
    if any(key == "vars" or key.startswith("vars.") for key in request.query_params):
        raise NotAFeed()
    return request.app.state.services.concourse


Feeds = Annotated[ConcourseService, Depends(_service)]


@router.get("/teams/{team}/pipelines/{pipeline}", summary="Builds in a Concourse pipeline")
def pipeline_builds(team: Name, pipeline: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    return atom(feeds.pipeline(team, pipeline), if_none_match)


@router.get("/teams/{team}/pipelines/{pipeline}/jobs/{job}", summary="Builds of a Concourse job")
def job_builds(team: Name, pipeline: Name, job: Name, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    return atom(feeds.job(team, pipeline, job), if_none_match)


@router.get("/teams/{team}/pipelines/{pipeline}/jobs/{job}/builds/{name}", summary="One Concourse job build")
def job_build(
    team: Name, pipeline: Name, job: Name, name: BuildName, feeds: Feeds, if_none_match: IfNoneMatch = None
) -> Response:
    return atom(feeds.job_build(team, pipeline, job, name), if_none_match)


@router.get("/builds/{number}", summary="One Concourse build by global ID")
def build(number: Number, feeds: Feeds, if_none_match: IfNoneMatch = None) -> Response:
    return atom(feeds.build(number), if_none_match)
