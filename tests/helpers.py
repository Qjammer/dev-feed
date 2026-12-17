import json
import unittest
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from fastapi.testclient import TestClient

from dev_feed.app import NOT_A_FEED, Activity, create_app
from dev_feed.bitbucket.service import BitbucketService
from dev_feed.cli import Cli
from dev_feed.github.service import GitHubService
from dev_feed.jira.api import JiraApi
from dev_feed.jira.service import JiraService
from dev_feed.service import Services

FIXTURES = Path(__file__).parent / "fixtures"
NS = {"a": "http://www.w3.org/2005/Atom", "df": "urn:dev-feed:1"}


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def child(element: ET.Element, path: str) -> ET.Element:
    """The element at `path` under `element`, which the test expects to be there."""
    found = element.find(path, NS)
    assert found is not None, path
    return found


class FakeCli(Cli):
    """Answers gh/bkt calls from fixtures: the first `answers` entry whose key is part of the command line wins."""

    def __init__(self, answers: dict) -> None:
        super().__init__()
        self.answers = answers
        self.calls = []

    def _answer(self, args: list[str]) -> Any:
        command = " ".join(args)
        self.calls.append(command)
        for key, value in self.answers.items():
            if key in command:
                if isinstance(value, Exception):
                    raise value
                return value() if callable(value) else value
        raise AssertionError(f"unexpected call: {command}")

    def json(self, args: list[str]) -> Any:
        return self._answer(args)

    def json_pages(self, args: list[str]) -> list:
        return self._answer(args)


class FakeJiraApi(JiraApi):
    """Answers Jira calls from fixtures: the first `answers` entry whose key is part of the call wins."""

    def __init__(self, answers: dict) -> None:
        super().__init__(FakeCli({}))
        self.answers = answers
        self.calls = []

    def _run(self, method: str, path: str, body: dict | None) -> dict:
        self.calls.append((method, path, body))
        for key, value in self.answers.items():
            if key in f"{method} {path} {body or ''}":
                if isinstance(value, Exception):
                    raise value
                return value
        raise AssertionError(f"unexpected call: {method} {path} {body}")


class FakeProvider:
    """Records each feed method called (`github.pr(repo, 63)` as ("github", "pr", repo, 63)) and answers with a fixed
    feed, or raises `error`."""

    def __init__(self, name: str, calls: list) -> None:
        self.name = name
        self.calls = calls
        self.error: Exception | None = None

    def __getattr__(self, method: str) -> Callable[..., bytes]:
        def feed(*args: str | int) -> bytes:
            self.calls.append((self.name, method, *args))
            if self.error:
                raise self.error
            return b"<feed/>"

        return feed


def fake_providers(calls: list) -> dict[str, FakeProvider]:
    return {name: FakeProvider(name, calls) for name in ("github", "bitbucket", "jira")}


def fake_services(providers: dict[str, FakeProvider]) -> Services:
    # The fakes answer any feed method, standing in for the three provider services.
    return Services(
        cast(GitHubService, providers["github"]),
        cast(BitbucketService, providers["bitbucket"]),
        cast(JiraService, providers["jira"]),
    )


class RouterTestCase(unittest.TestCase):
    """The whole app, with fake provider services that record which feed each URL asks for."""

    def setUp(self) -> None:
        self.calls = []
        self.providers = fake_providers(self.calls)
        self.activity = Activity()
        self.client = TestClient(create_app(fake_services(self.providers), self.activity))

    def call(self, path: str) -> tuple:
        """The feed method a URL calls, with its arguments."""
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return self.calls[-1]

    def assert_not_a_feed(self, path: str) -> None:
        response = self.client.get(path)
        self.assertEqual(
            (response.status_code, response.text),
            (404, NOT_A_FEED),
            path,
        )
        self.assertEqual(self.calls, [], path)
