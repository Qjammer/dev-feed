import unittest

from dev_feed.cli import Cli, CliError, parse_concatenated


class CliTest(unittest.TestCase):
    def test_paginated_arrays_are_joined(self) -> None:
        self.assertEqual(parse_concatenated('[{"a": 1}]\n[{"a": 2}][]'), [{"a": 1}, {"a": 2}])
        self.assertEqual(parse_concatenated(""), [])

    def test_rate_limit_detection(self) -> None:
        self.assertTrue(CliError(["gh"], "gh: API rate limit exceeded for user (HTTP 403)").rate_limited)
        self.assertTrue(CliError(["bkt"], "Error: 429 Too Many Requests").rate_limited)
        self.assertFalse(CliError(["bkt"], "Error: 401 Unauthorized").rate_limited)

    def test_not_found_detection(self) -> None:
        # What gh 2.45 and bkt 0.14 print for a PR that doesn't exist.
        self.assertTrue(CliError(["gh"], "gh: Not Found (HTTP 404)").not_found)
        self.assertTrue(CliError(["bkt"], "Error: 404 Not Found: Not Found").not_found)
        self.assertFalse(CliError(["gh"], "error connecting to api.github.com").not_found)

    def test_failed_command_raises(self) -> None:
        with self.assertRaises(CliError):
            Cli().run(["false"])
        with self.assertRaises(CliError):
            Cli().run(["/nonexistent/dev-feed-binary"])

    def test_slow_command_times_out(self) -> None:
        with self.assertRaises(CliError) as caught:
            Cli(timeout=0.2).run(["sleep", "5"])

        self.assertIn("timed out", str(caught.exception))
