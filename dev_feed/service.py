"""The feeds the app serves, by provider: services.github.pr(...), services.bitbucket.branch(...),
services.jira.sprint(...). A provider is None when it is disabled in the configuration."""

from dataclasses import dataclass

from dev_feed.bitbucket.api import Bitbucket
from dev_feed.bitbucket.service import BitbucketService
from dev_feed.cli import Cli
from dev_feed.concourse.service import ConcourseService
from dev_feed.config import settings
from dev_feed.feeds import Feeds
from dev_feed.github.api import GitHub
from dev_feed.github.service import GitHubService
from dev_feed.jira.api import JiraApi
from dev_feed.jira.service import JiraService
from dev_feed.store import Store


@dataclass
class Services:
    github: GitHubService | None
    bitbucket: BitbucketService | None
    jira: JiraService | None
    concourse: ConcourseService | None = None

    @classmethod
    def create(cls, cli: Cli, store: Store) -> "Services":
        feeds = Feeds(store)
        concourse = settings.concourse
        return cls(
            GitHubService(GitHub(cli), store, feeds) if settings.github is not None else None,
            BitbucketService(Bitbucket(cli), store, feeds) if settings.bitbucket is not None else None,
            JiraService(JiraApi(cli), store, feeds) if settings.jira is not None else None,
            ConcourseService(concourse, cli, store, feeds) if concourse is not None else None,
        )
