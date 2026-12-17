"""The Jira feeds: what each one refreshes, which stored entries it shows, and its title."""

from dev_feed.atom import ID_PREFIX, Entry, build_feed
from dev_feed.config import settings
from dev_feed.feeds import Feeds
from dev_feed.jira.api import JiraApi
from dev_feed.jira.issue import JiraIssues
from dev_feed.jira.sprint import JiraSprints
from dev_feed.store import Store


class JiraService:
    def __init__(self, api: JiraApi, store: Store, feeds: Feeds) -> None:
        config = settings.jira
        if config is None:
            raise RuntimeError("Jira is not configured")
        self.site = f"https://{config.site}"
        self.feeds = feeds
        self.issues = JiraIssues(api, store)
        self.sprints = JiraSprints(api, store)

    def issue(self, project: str, number: int) -> bytes:
        """Everything on one issue; for an epic, also the issues added to it."""
        key = f"{project}-{number}"

        def render(entries: list[Entry]) -> bytes:
            title = f"{key}: {entries[0].subject_title}" if entries else key
            return build_feed(f"{ID_PREFIX}feed/jira/{key}", title, f"{self.site}/browse/{key}", entries)

        return self.feeds.serve(
            "jira",
            ("issue", project, number),
            lambda: self.issues.refresh_issue(project, number),
            lambda: self.issues.entries(project, number, settings.feed_max),
            render,
        )

    def new_issues(self, project: str) -> bytes:
        """The creation of each issue in a project."""
        return self.feeds.serve(
            "jira",
            ("new_issues", project),
            lambda: self.issues.refresh_new_issues(project),
            lambda: self.issues.new_issue_entries(project, settings.new_feed_max),
            lambda entries: build_feed(
                f"{ID_PREFIX}feed/jira/{project}/issues/new",
                f"New issues in {project}",
                f"{self.site}/browse/{project}",
                entries,
            ),
        )

    def new_sprints(self, project: str) -> bytes:
        """The creation of each sprint on a project's boards."""
        return self.feeds.serve(
            "jira",
            ("new_sprints", project),
            lambda: self.sprints.refresh_new_sprints(project),
            lambda: self.sprints.new_sprint_entries(project, settings.new_feed_max),
            lambda entries: build_feed(
                f"{ID_PREFIX}feed/jira/{project}/sprints/new",
                f"New sprints in {project}",
                f"{self.site}/browse/{project}",
                entries,
            ),
        )

    def sprint(self, number: int) -> bytes:
        """One sprint's creation, start and completion, and the issues added to it."""

        def render(entries: list[Entry]) -> bytes:
            title = f"Sprint {entries[0].subject_title}" if entries else f"Sprint {number}"
            return build_feed(
                f"{ID_PREFIX}feed/jira/sprint/{number}",
                title,
                entries[0].subject_url if entries else self.site,
                entries,
            )

        return self.feeds.serve(
            "jira",
            ("sprint", number),
            lambda: self.sprints.refresh_sprint(number),
            lambda: self.sprints.entries(number, settings.feed_max),
            render,
        )
