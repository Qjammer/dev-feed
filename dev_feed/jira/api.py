"""Jira: the REST API adapter (curl through secsh), and the issue fields the feeds ask for."""

import json
import os

from dev_feed.cli import Cli, CliError
from dev_feed.config import JiraConfig, settings

ISSUE_FIELDS = ["summary", "issuetype", "status", "created", "updated", "creator", "reporter", "parent", "description"]


class JiraApi:
    """Calls Jira's REST API with curl, through secsh so the token never reaches dev-feed (see the README)."""

    def __init__(self, cli: Cli) -> None:
        self.cli = cli
        config = settings.jira
        if config is None:
            raise ValueError("Jira is not configured (add JiraConfig to providers)")
        self.config: JiraConfig = config
        token = os.environ.get("DEV_FEED_JIRA_TOKEN", "")
        if not token:
            raise ValueError("Jira needs DEV_FEED_JIRA_TOKEN set to the secsh reference of its API token")
        self.token = token

    def _run(self, method: str, path: str, body: dict | None) -> dict:
        url = f"https://api.atlassian.com/ex/jira/{self.config.cloud_id}{path}"
        command = (
            'curl -sS -f --max-time "$2" -X "$1" -H "Accept: application/json" -H "Content-Type: application/json" '
            '-u "$JIRA_EMAIL:$JIRA_TOKEN" "$3"' + (" --data-binary @-" if body is not None else "")
        )
        args = [
            "secsh",
            "run",
            "-d",
            "local",
            "-e",
            f"JIRA_TOKEN=(({self.token}))",
            "-e",
            f"JIRA_EMAIL={self.config.email}",
            "--",
            "sh",
            "-c",
            command,
            "jira",
            method,
            str(settings.cli_timeout_seconds),
            url,
        ]
        try:
            return json.loads(self.cli.run(args, json.dumps(body) if body is not None else None))
        except CliError as error:
            raise CliError(["jira", method, path], str(error).split(": ", 1)[-1]) from None

    def get(self, path: str) -> dict:
        return self._run("GET", path, None)

    def post(self, path: str, body: dict) -> dict:
        return self._run("POST", path, body)

    def search(self, jql: str, fields: list[str], expand: str = "", pages: int = 4) -> list[dict]:
        body = {"jql": jql, "maxResults": 50, "fields": fields}
        if expand:
            body["expand"] = expand
        issues = []
        for _ in range(pages):
            page = self.post("/rest/api/2/search/jql", body)
            issues += page.get("issues", [])
            if not page.get("nextPageToken"):
                break
            body["nextPageToken"] = page["nextPageToken"]
        return issues

    def get_all(self, path: str, key: str, total: int) -> list[dict]:
        """The `key` values of every page of an offset-paged list of `total` items."""
        values, start = [], 0
        while start < total:
            page = self.get(f"{path}{'&' if '?' in path else '?'}startAt={start}&maxResults=100")
            values += page.get(key, [])
            if not page.get(key):
                break
            start += len(page[key])
        return values
