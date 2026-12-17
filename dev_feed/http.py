"""What the providers' routers share: path parameters, the request's If-None-Match, and the Atom response with its
ETag, with what the OpenAPI document says about them."""

import hashlib
import re
from typing import Annotated

from fastapi import Header, Path
from fastapi.responses import Response

ATOM_TYPE = "application/atom+xml; charset=utf-8"
# What git allows in a branch name, roughly: no spaces or control characters, no empty, "." or ".." parts.
BRANCH = re.compile(r"[^\s~^:?*\[\\]+")

# An owner, workspace or repo name. "." and ".." also match, and are rejected by `repo_path`.
Name = Annotated[
    str, Path(pattern=r"^[A-Za-z0-9_.-]+$", description="Owner, workspace or repository name, as in the host's URL.")
]
Number = Annotated[int, Path(gt=0, description="The number in the host's URL: PR, run, pipeline, issue or sprint.")]
Branch = Annotated[str, Path(description="Branch name, slashes included (`feature/x`), or URL-encoded.")]
IfNoneMatch = Annotated[
    str | None, Header(description="The ETag of the copy the reader has; answered with 304 when it's still current.")
]


class AtomResponse(Response):
    media_type = ATOM_TYPE


TEXT = {"text/plain": {"schema": {"type": "string"}}}
# The responses every feed endpoint can give (the routers declare them; the app drops FastAPI's 422, which it answers
# with a 404).
FEED_RESPONSES: dict[int | str, dict] = {
    200: {
        "description": "The feed: an Atom document, newest entry first, with an ETag. Its entries' category terms "
        "(`type:`, `state:`, `author:`, `pr:`, `branch:`, `run:`, `commit:`, `issue:`, ...) are what a "
        "subscription filters on.",
        "content": {ATOM_TYPE: {"schema": {"type": "string"}}},
    },
    304: {"description": "Not Modified: the If-None-Match ETag is still the feed's."},
    404: {
        "description": "Not a feed URL, or the host doesn't know what it names (the text says which).",
        "content": TEXT,
    },
    502: {"description": "The host failed and nothing is stored for this feed yet.", "content": TEXT},
}


class NotAFeed(Exception):
    """The URL has a feed's shape, but a part of it can't name what it should (the app answers 404)."""


def repo_path(owner: str, repo: str) -> str:
    """`owner/repo`, as the hosts' APIs take it."""
    if {owner, repo} & {".", ".."}:
        raise NotAFeed()
    return f"{owner}/{repo}"


def branch_name(branch: str) -> str:
    if not BRANCH.fullmatch(branch) or {"", ".", ".."} & set(branch.split("/")):
        raise NotAFeed()
    return branch


def atom(body: bytes, if_none_match: str | None) -> Response:
    """The feed, or 304 Not Modified when the reader already has this version."""
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    if if_none_match == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return AtomResponse(body, 200, {"ETag": etag})
