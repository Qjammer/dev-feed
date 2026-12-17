"""dev-feed's settings.

Settings come from a Python settings file, by default `~/.config/dev-feed/settings.py`
(`$XDG_CONFIG_HOME/dev-feed/settings.py`); set `DEV_FEED_SETTINGS` to use another file. The file defines a
`settings = Settings(...)` value using the configuration classes below; see the README for an example.

Credentials never go in the settings file: they come from the environment (for Jira, the `DEV_FEED_JIRA_TOKEN`
reference that `secsh` resolves), and GitHub and Bitbucket use the `gh` and `bkt` logins.

The state directory defaults to `$XDG_CACHE_HOME/dev-feed` (or `~/.cache/dev-feed`); `DEV_FEED_HOME` overrides it
for one process, as `make serve` uses.
"""

import importlib.util
import os
from pathlib import Path
from typing import TypeVar

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError, field_validator

DEFAULT_IGNORED_FIELDS = frozenset(
    {
        "Rank",
        "Clasificación",
        "RemoteIssueLink",
        "Attachment",
        "timeestimate",
        "timeoriginalestimate",
        "timespent",
        "WorklogId",
    }
)


def _cache_dir() -> Path:
    """dev-feed in the XDG cache directory ($XDG_CACHE_HOME, by default ~/.cache), or $DEV_FEED_HOME when set."""
    override = os.environ.get("DEV_FEED_HOME")
    if override:
        return Path(override)
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "dev-feed"


class GitHubConfig(BaseModel):
    """GitHub feeds. Uses the existing `gh` CLI login."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class BitbucketConfig(BaseModel):
    """Bitbucket feeds. Uses the existing `bkt` CLI login."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class JiraConfig(BaseModel):
    """Jira feeds. The API token itself comes from the `DEV_FEED_JIRA_TOKEN` environment variable."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Jira site host, e.g. "example.atlassian.net".
    site: str = Field(min_length=1)
    # Cloud id of the site's API endpoint: api.atlassian.com/ex/jira/<cloud id>.
    cloud_id: str = Field(min_length=1)
    # Atlassian account email.
    email: str = Field(min_length=1)
    # Changes to these fields aren't entries (Rank and its Spanish name are logged on every drag in a board).
    ignored_fields: frozenset[str] = DEFAULT_IGNORED_FIELDS


class ConcourseConfig(BaseModel):
    """Concourse build feeds. Uses an existing `fly` target."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    url: AnyHttpUrl
    target: str = Field(min_length=1)

    @field_validator("url")
    @classmethod
    def _origin(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if url.path not in (None, "/") or any(
            part is not None for part in (url.username, url.password, url.query, url.fragment)
        ):
            raise ValueError("use the Concourse origin, e.g. https://ci.example.com")
        return url


ProviderConfig = GitHubConfig | BitbucketConfig | JiraConfig | ConcourseConfig
ProviderT = TypeVar("ProviderT", bound=BaseModel)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Where the state database lives.
    home: Path = Field(default_factory=_cache_dir)
    port: int = 8471
    # A feed refreshed from its host this recently is served from the store without asking the host again.
    cache_seconds: int = 60
    # A socket-activated server exits after this long without requests; systemd starts it again on the next one.
    idle_exit_seconds: int = 15 * 60

    # The most entries in the feed of one thing (a PR, branch, run, issue or sprint), and in a `/new` feed.
    feed_max: int = 200
    new_feed_max: int = 50
    content_max_chars: int = 8000
    events_keep_days: int = 90
    # A refresh asks GitHub for the inline comments since the PR's previous refresh, less this margin (clock skew).
    comments_margin_minutes: int = 15

    # Each gh/bkt/curl call gives up after this long (opencode-feeds gives up on a fetch after 20 s).
    cli_timeout_seconds: int = 15
    backoff_min_seconds: int = 15 * 60
    backoff_max_seconds: int = 2 * 60 * 60

    # The providers to serve: one configuration object per provider instance, e.g. [GitHubConfig(), JiraConfig(...)].
    # The same provider kind can appear more than once (for example, one GitHubConfig per account).
    # GitHub is enabled by default; setting this replaces the default list.
    providers: tuple[ProviderConfig, ...] = (GitHubConfig(),)

    @field_validator("providers", mode="before")
    @classmethod
    def _providers_as_sequence(cls, value: object) -> object:
        # Allow a set as well as a list: providers = {GitHubConfig(), BitbucketConfig()}.
        if isinstance(value, (set, frozenset)):
            return list(value)
        return value

    def _provider(self, kind: type[ProviderT]) -> ProviderT | None:
        return next((provider for provider in self.providers if isinstance(provider, kind)), None)

    @property
    def github(self) -> GitHubConfig | None:
        return self._provider(GitHubConfig)

    @property
    def bitbucket(self) -> BitbucketConfig | None:
        return self._provider(BitbucketConfig)

    @property
    def jira(self) -> JiraConfig | None:
        return self._provider(JiraConfig)

    @property
    def concourse(self) -> ConcourseConfig | None:
        return self._provider(ConcourseConfig)


class SettingsError(Exception):
    """The settings file is missing a `settings` value or could not be loaded."""


def settings_file() -> Path:
    """The settings file to load: `$DEV_FEED_SETTINGS`, else `$XDG_CONFIG_HOME/dev-feed/settings.py`."""
    override = os.environ.get("DEV_FEED_SETTINGS")
    if override:
        return Path(override).expanduser()
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "dev-feed" / "settings.py"


def load_settings(path: Path | None = None) -> Settings:
    """Load the `settings` value of a Python settings file; without a file, use the defaults."""
    path = path or settings_file()
    if not path.exists():
        return Settings()
    spec = importlib.util.spec_from_file_location("dev_feed_settings", path)
    if spec is None or spec.loader is None:
        raise SettingsError(f"could not load settings file {path}")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (ValidationError, SettingsError):
        raise
    except Exception as error:
        raise SettingsError(f"could not load settings file {path}: {error}") from error
    settings = getattr(module, "settings", None)
    if not isinstance(settings, Settings):
        raise SettingsError(f"{path} must define `settings = Settings(...)`")
    return settings


settings = load_settings()
