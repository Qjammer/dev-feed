"""What Jira's issue and sprint feeds share: who did something, an issue added to an epic or sprint, and
changelog values."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from dev_feed.config import settings
from dev_feed.formats import iso


def issue_url(key: str) -> str:
    config = settings.jira
    if config is None:
        raise RuntimeError("Jira is not configured")
    return f"https://{config.site}/browse/{key}"


def person(user: dict | None) -> tuple[str, str]:
    """A Jira user's account id and name ("Jira" for automations without one)."""
    user = user or {}
    return user.get("accountId", ""), user.get("displayName") or "Jira"


def ids(value: str | None) -> set[str]:
    """The ids in a changelog value like "8717, 8718"."""
    return {part.strip() for part in (value or "").split(",") if part.strip()}


def jql_time(at: str) -> str:
    """JQL takes "yyyy-MM-dd HH:mm" in the user's time zone; going back a day covers any zone and clock skew."""
    moment = datetime.fromisoformat(at) - timedelta(days=1)
    return moment.strftime("%Y-%m-%d %H:%M")


@dataclass(frozen=True)
class Addition:
    """An issue added to an epic or a sprint: by a change in its history, or by being created in it."""

    key: str  # the part of the entry id after the type
    published: str
    author: str
    author_name: str
    verb: str
    issue_url: str
    issuetype: str
    project: str


def addition(issue: dict, history: dict | None) -> Addition:
    fields = issue["fields"]
    if history:
        author, name = person(history.get("author"))
        key, published, verb = f"added/{issue['key']}/{history['id']}", history["created"], "added"
    else:
        author, name = person(fields.get("creator") or fields.get("reporter"))
        key, published, verb = f"added/{issue['key']}/created", fields["created"], "created"
    return Addition(
        key=key,
        published=iso(published),
        author=author,
        author_name=name,
        verb=f'{verb} {issue["key"]} "{fields["summary"]}"',
        issue_url=issue_url(issue["key"]),
        issuetype=fields["issuetype"]["name"],
        project=issue["key"].rsplit("-", 1)[0],
    )
