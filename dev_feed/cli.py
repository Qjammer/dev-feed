"""Run `gh api` / `bkt api` and parse their JSON. Never reads or passes tokens: the CLIs use their own logins."""

import json
import subprocess
from typing import Any

from dev_feed.config import settings

RATE_LIMIT_MARKERS = ("rate limit", "429", "too many requests", "secondary rate")
NOT_FOUND_MARKERS = ("http 404", "404 not found", "returned error: 404")


class CliError(Exception):
    def __init__(self, args: list[str], message: str) -> None:
        super().__init__(f"{' '.join(args[:3])}: {message}")
        self.rate_limited = any(marker in message.lower() for marker in RATE_LIMIT_MARKERS)
        self.not_found = any(marker in message.lower() for marker in NOT_FOUND_MARKERS)


def parse_concatenated(text: str) -> list:
    """`gh api --paginate` prints one JSON array per page back to back (gh 2.45 has no --slurp)."""
    decoder = json.JSONDecoder()
    items, pos = [], 0
    text = text.strip()
    while pos < len(text):
        value, pos = decoder.raw_decode(text, pos)
        items.extend(value if isinstance(value, list) else [value])
        while pos < len(text) and text[pos].isspace():
            pos += 1
    return items


class Cli:
    def __init__(self, timeout: float = settings.cli_timeout_seconds) -> None:
        self.timeout = timeout

    def run(self, args: list[str], input: str | None = None) -> str:
        try:
            result = subprocess.run(args, input=input, capture_output=True, text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise CliError(args, f"timed out after {self.timeout}s") from None
        except OSError as error:
            raise CliError(args, str(error)) from None
        if result.returncode != 0:
            raise CliError(args, (result.stderr or result.stdout).strip()[-500:])
        return result.stdout

    def json(self, args: list[str]) -> Any:
        return json.loads(self.run(args))

    def json_pages(self, args: list[str]) -> list:
        return parse_concatenated(self.run(args))
