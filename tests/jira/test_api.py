import os
import unittest

from dev_feed.cli import Cli, CliError
from dev_feed.config import settings
from dev_feed.jira.api import JiraApi


class JiraApiTest(unittest.TestCase):
    class RecordingCli(Cli):
        def __init__(self, output: str = "{}", error: Exception | None = None) -> None:
            super().__init__()
            self.output, self.error, self.calls = output, error, []

        def run(self, args: list[str], input: str | None = None) -> str:
            self.calls.append((args, input))
            if self.error:
                raise self.error
            return self.output

    def test_curl_through_secsh_without_the_token_value(self) -> None:
        cli = self.RecordingCli('{"ok": true}')

        result = JiraApi(cli).post("/rest/api/2/search/jql", {"jql": "project = ABC"})

        args, body = cli.calls[0]
        self.assertEqual(result, {"ok": True})
        # The token reaches curl through secsh, by its reference: its value never passes through dev-feed.
        token = os.environ["DEV_FEED_JIRA_TOKEN"]
        self.assertEqual(args[:6], ["secsh", "run", "-d", "local", "-e", f"JIRA_TOKEN=(({token}))"])
        jira = settings.jira
        assert jira is not None
        self.assertEqual(args[-1], f"https://api.atlassian.com/ex/jira/{jira.cloud_id}/rest/api/2/search/jql")
        self.assertIn("--data-binary @-", args[args.index("-c") + 1])
        self.assertEqual(body, '{"jql": "project = ABC"}')

    def test_errors_name_the_jira_call(self) -> None:
        cli = self.RecordingCli(
            error=CliError(["secsh", "run", "-d"], "curl: (22) The requested URL returned error: 404")
        )

        with self.assertRaises(CliError) as caught:
            JiraApi(cli).get("/rest/api/2/issue/ABC-1")

        self.assertTrue(caught.exception.not_found)
        self.assertTrue(str(caught.exception).startswith("jira GET /rest/api/2/issue/ABC-1: "))
