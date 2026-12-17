"""The HTTP API: each provider's router serves its feeds at the URL of the thing they follow, behind the server's
address (https://github.com/o/r/pull/1 is served at /github.com/o/r/pull/1). Only those shapes are served, so the
server never forwards an arbitrary path to an API; anything else is a 404."""

import logging
import threading
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import PlainTextResponse, Response
from starlette.middleware.base import RequestResponseEndpoint

from dev_feed.bitbucket import router as bitbucket
from dev_feed.concourse import router as concourse
from dev_feed.feeds import HostUnavailable, NotFound
from dev_feed.github import router as github
from dev_feed.http import NotAFeed
from dev_feed.jira import router as jira
from dev_feed.service import Services

log = logging.getLogger("dev_feed.app")

NOT_A_FEED = "Not a dev-feed feed. See /openapi.json or the README for the feed URLs.\n"
DESCRIPTION = """Atom feeds of GitHub and Bitbucket PRs, branches and CI runs, GitHub issues, Jira issues and sprints,
and Concourse builds.

A feed's URL is the thing's own URL with `https://` replaced by `http://127.0.0.1:8471/`: the feed of
`https://github.com/o/r/pull/1` is `http://127.0.0.1:8471/github.com/o/r/pull/1`. A request refreshes the feed from its
host unless it was refreshed in the last minute. Entries are newest first; each carries category terms (`type:`,
`state:`, `author:`, ...) that subscriptions filter on."""


class Activity:
    """Requests in progress and when the last one ended, for the server's idle exit."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.active = 0
        self.last_request = time.monotonic()

    def begin(self) -> None:
        with self.lock:
            self.active += 1
            self.last_request = time.monotonic()

    def end(self) -> None:
        with self.lock:
            self.active -= 1
            self.last_request = time.monotonic()

    def idle_for(self) -> float:
        with self.lock:
            return 0.0 if self.active else time.monotonic() - self.last_request


def _not_a_feed(request: Request, error: Exception) -> PlainTextResponse:
    return PlainTextResponse(NOT_A_FEED, 404)


def _not_found(request: Request, error: Exception) -> PlainTextResponse:  # NotFound
    return PlainTextResponse(f"{error}\n", 404)


def _host_unavailable(request: Request, error: Exception) -> PlainTextResponse:  # HostUnavailable
    return PlainTextResponse(f"{error}\n", 502)


def _openapi(app: FastAPI) -> dict:
    """FastAPI's OpenAPI document, without the 422 it adds for invalid parameters: the app answers those with 404."""
    if app.openapi_schema is None:
        document = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
        for operations in document["paths"].values():
            for operation in operations.values():
                operation["responses"].pop("422", None)
        for unused in ("HTTPValidationError", "ValidationError"):
            document.get("components", {}).get("schemas", {}).pop(unused, None)
        app.openapi_schema = document
    return app.openapi_schema


def create_app(services: Services, activity: Activity) -> FastAPI:
    app = FastAPI(title="dev-feed", description=DESCRIPTION, version="1", redoc_url=None)
    app.openapi = lambda: _openapi(app)
    # The routers' endpoints get their provider's service from here.
    app.state.services = services
    if services.github is not None:
        app.include_router(github.router)
    if services.bitbucket is not None:
        app.include_router(bitbucket.router)
    if services.jira is not None:
        app.include_router(jira.router)
    if services.concourse is not None:
        app.include_router(concourse.router, prefix=f"/{services.concourse.site}")
    app.add_exception_handler(404, _not_a_feed)
    app.add_exception_handler(RequestValidationError, _not_a_feed)
    app.add_exception_handler(NotAFeed, _not_a_feed)
    app.add_exception_handler(NotFound, _not_found)
    app.add_exception_handler(HostUnavailable, _host_unavailable)

    @app.middleware("http")
    async def track(request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.monotonic()
        activity.begin()
        try:
            response = await call_next(request)
        finally:
            activity.end()
        log.info("%s %s %s %.1fs", request.method, request.url.path, response.status_code, time.monotonic() - started)
        return response

    return app
