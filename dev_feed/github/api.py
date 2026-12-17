"""GitHub: the `gh api` adapter, and what every GitHub feed needs."""

from datetime import datetime
from typing import Any
from urllib.parse import quote

from dev_feed.cli import Cli

URL = "https://github.com/"


class GitHub:
    """Calls GitHub's REST API with `gh api`, which uses its own login."""

    def __init__(self, cli: Cli) -> None:
        self.cli = cli

    def get(self, path: str) -> Any:
        return self.cli.json(["gh", "api", path])

    def get_all(self, path: str) -> list:
        """Every page of a list."""
        return self.cli.json_pages(["gh", "api", "--paginate", path])


def quote_ref(name: str) -> str:
    """A branch name as one path segment (branch names can contain slashes)."""
    return quote(name, safe="")


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value)
