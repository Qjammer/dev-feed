import tempfile
import unittest
from pathlib import Path
from typing import cast

from fastapi.testclient import TestClient

from dev_feed.app import Activity, create_app
from dev_feed.feeds import HostUnavailable, NotFound
from dev_feed.github.service import GitHubService
from dev_feed.service import Services
from dev_feed.store import Store
from tests.github.test_service import FakePrs, github_service
from tests.helpers import RouterTestCase, fake_providers, fake_services

PR = "/github.com/Example-Org/reports/pull/63"
ATOM = "application/atom+xml; charset=utf-8"


class AppTest(RouterTestCase):
    def test_other_sites_and_paths_are_not_feeds(self) -> None:
        for path in ["/", "/etc/passwd", "/gitlab.com/a/b/pull/1", "/github.com", "/bitbucket.org"]:
            self.assert_not_a_feed(path)

    def test_the_feed_and_its_etag(self) -> None:
        response = self.client.get(PR)

        self.assertEqual((response.headers["content-type"], response.content), (ATOM, b"<feed/>"))
        etag = response.headers["etag"]
        self.assertTrue(etag.startswith('"'))
        again = self.client.get(PR, headers={"If-None-Match": etag})
        self.assertEqual((again.status_code, again.content, again.headers["etag"]), (304, b"", etag))
        self.assertEqual(self.client.get(PR, headers={"If-None-Match": '"other"'}).status_code, 200)

    def test_what_the_host_doesnt_know_is_404(self) -> None:
        self.providers["github"].error = NotFound("github doesn't know this: gh: Not Found (HTTP 404)")

        response = self.client.get(PR)

        self.assertEqual(
            (response.status_code, response.text), (404, "github doesn't know this: gh: Not Found (HTTP 404)\n")
        )

    def test_a_host_failure_with_nothing_stored_is_502(self) -> None:
        self.providers["jira"].error = HostUnavailable("Couldn't read jira: timed out")

        response = self.client.get("/example.atlassian.net/browse/ABC-9905")

        self.assertEqual((response.status_code, response.text), (502, "Couldn't read jira: timed out\n"))

    def test_only_get(self) -> None:
        self.assertEqual(self.client.post(PR).status_code, 405)

    def test_requests_reset_the_idle_clock(self) -> None:
        before = self.activity.last_request

        self.client.get(PR)

        self.assertGreater(self.activity.last_request, before)
        self.assertEqual(self.activity.active, 0)


class OpenApiTest(RouterTestCase):
    def test_invalid_parameters_are_documented_as_404_not_422(self) -> None:
        document = self.client.get("/openapi.json").json()

        responses = [operation["responses"] for path in document["paths"].values() for operation in path.values()]
        self.assertTrue(responses)
        self.assertFalse([r for r in responses if "422" in r])
        self.assertNotIn("HTTPValidationError", document.get("components", {}).get("schemas", {}))


class DisabledProvidersTest(unittest.TestCase):
    def test_disabled_providers_have_no_routes(self) -> None:
        providers = fake_providers([])
        services = Services(cast(GitHubService, providers["github"]), None, None)
        client = TestClient(create_app(services, Activity()))

        self.assertEqual(client.get(PR).status_code, 200)
        for path in ["/bitbucket.org/example-team/app/pull-requests/1", "/example.atlassian.net/browse/ABC-1"]:
            response = client.get(path)
            self.assertEqual(response.status_code, 404, path)
        document = client.get("/openapi.json").json()
        self.assertFalse([p for p in document["paths"] if "bitbucket" in p or "atlassian" in p])


class FeedOverHttpTest(unittest.TestCase):
    def test_a_real_feed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "state.sqlite3")
            services = fake_services(fake_providers([]))
            services.github = github_service(store, FakePrs(store))
            client = TestClient(create_app(services, Activity()))

            response = client.get("/github.com/Example-Org/classroom/pull/1187")
            store.close()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(int(response.headers["content-length"]), len(response.content))
        self.assertIn(b"grace approved", response.content)
