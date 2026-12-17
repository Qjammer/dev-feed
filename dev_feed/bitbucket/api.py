"""Bitbucket Cloud: the `bkt api` adapter, and what every Bitbucket feed needs."""

from urllib.parse import quote

from dev_feed.cli import Cli

URL = "https://bitbucket.org/"


class Bitbucket:
    """Calls Bitbucket's REST API with `bkt api`, which uses its own login. `params` are `name=value` query parameters
    (a name can repeat)."""

    def __init__(self, cli: Cli) -> None:
        self.cli = cli

    def get(self, path: str, *params: str) -> dict:
        args = ["bkt", "api", path]
        for param in params:
            args += ["-P", param]
        return self.cli.json([*args, "--json"])

    def get_all(self, path: str, *params: str) -> list[dict]:
        """The values of every page of a list."""
        page = self.get(path, *params)
        values = page.get("values", [])
        while page.get("next"):
            page = self.cli.json(["bkt", "api", page["next"], "--json"])
            values += page.get("values", [])
        return values


def quote_ref(name: str) -> str:
    """A branch name as one path segment (branch names can contain slashes)."""
    return quote(name, safe="")
