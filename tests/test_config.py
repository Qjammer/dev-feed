import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pydantic import ValidationError

from dev_feed.config import (
    BitbucketConfig,
    GitHubConfig,
    JiraConfig,
    Settings,
    SettingsError,
    load_settings,
)


class SettingsTest(unittest.TestCase):
    def test_defaults(self) -> None:
        with mock.patch.dict("os.environ", {"HOME": "/home/u"}, clear=True):
            default = Settings()
        self.assertEqual(default.providers, (GitHubConfig(),))
        self.assertIsNotNone(default.github)
        self.assertIsNone(default.bitbucket)
        self.assertIsNone(default.jira)
        self.assertEqual(default.port, 8471)

    def test_providers_are_configuration_objects(self) -> None:
        jira = JiraConfig(site="jira.example.com", cloud_id="cloud", email="user@example.com")
        configured = Settings(providers=[BitbucketConfig(), GitHubConfig(), jira])

        self.assertEqual(configured.providers, (BitbucketConfig(), GitHubConfig(), jira))
        self.assertIsNotNone(configured.github)
        self.assertIsNotNone(configured.bitbucket)
        self.assertEqual(configured.jira, jira)

    def test_providers_can_be_a_set(self) -> None:
        configured = Settings(providers={GitHubConfig(), BitbucketConfig()})

        self.assertEqual(set(configured.providers), {GitHubConfig(), BitbucketConfig()})

    def test_duplicate_provider_kinds_are_allowed(self) -> None:
        work, personal = GitHubConfig(), GitHubConfig()
        configured = Settings(providers=[work, personal, JiraConfig(site="a.example", cloud_id="c", email="a@b.c")])

        self.assertEqual(configured.providers, (work, personal, configured.jira))

    def test_provider_configs_are_validated(self) -> None:
        with self.assertRaises(ValidationError):
            JiraConfig.model_validate({"site": "jira.example.com"})
        with self.assertRaises(ValidationError):
            JiraConfig.model_validate({"site": "", "cloud_id": "cloud", "email": "user@example.com"})
        with self.assertRaises(ValidationError):
            GitHubConfig.model_validate({"unknown": 1})

    def test_a_bad_value_fails_at_start(self) -> None:
        with self.assertRaises(ValidationError):
            Settings(port="eighty")

    def test_the_home_is_in_the_xdg_cache_directory_unless_dev_feed_home_is_set(self) -> None:
        def home(**env: str) -> Path:
            with mock.patch.dict("os.environ", {"HOME": "/home/u", **env}, clear=True):
                return Settings().home

        self.assertEqual(home(), Path("/home/u/.cache/dev-feed"))
        self.assertEqual(home(XDG_CACHE_HOME="/var/cache/u"), Path("/var/cache/u/dev-feed"))
        self.assertEqual(home(XDG_CACHE_HOME=""), Path("/home/u/.cache/dev-feed"))
        self.assertEqual(home(XDG_CACHE_HOME="/var/cache/u", DEV_FEED_HOME="/tmp/trial"), Path("/tmp/trial"))
        self.assertEqual(home(DEV_FEED_HOME=""), Path("/home/u/.cache/dev-feed"))


class LoadSettingsTest(unittest.TestCase):
    def test_without_a_settings_file_the_defaults_are_used(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            loaded = load_settings(Path(tmp) / "missing.py")
        self.assertEqual(loaded, Settings())

    def test_a_python_settings_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.py"
            path.write_text(
                "from dev_feed.config import BitbucketConfig, GitHubConfig, JiraConfig, Settings\n"
                "settings = Settings(\n"
                "    port=8472,\n"
                "    providers=[\n"
                "        GitHubConfig(),\n"
                "        BitbucketConfig(),\n"
                "        JiraConfig(site='jira.example.com', cloud_id='cloud', email='user@example.com'),\n"
                "    ],\n"
                ")\n",
                encoding="utf8",
            )
            loaded = load_settings(path)

        jira = loaded.jira
        assert jira is not None
        self.assertEqual(loaded.port, 8472)
        self.assertEqual(len(loaded.providers), 3)
        self.assertEqual(jira.site, "jira.example.com")
        self.assertEqual(jira.cloud_id, "cloud")
        self.assertEqual(jira.email, "user@example.com")

    def test_a_file_without_a_settings_value_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.py"
            path.write_text("port = 8472\n", encoding="utf8")
            with self.assertRaises(SettingsError):
                load_settings(path)

    def test_a_file_that_fails_to_load_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.py"
            path.write_text("import does_not_exist\n", encoding="utf8")
            with self.assertRaises(SettingsError):
                load_settings(path)

    def test_the_settings_file_path_can_come_from_the_environment(self) -> None:
        with mock.patch.dict(
            "os.environ", {"XDG_CONFIG_HOME": "/conf", "DEV_FEED_SETTINGS": "~/custom.py"}, clear=True
        ):
            from dev_feed.config import settings_file

            self.assertEqual(settings_file(), Path.home() / "custom.py")
        with mock.patch.dict("os.environ", {"XDG_CONFIG_HOME": "/conf"}, clear=True):
            from dev_feed.config import settings_file

            self.assertEqual(settings_file(), Path("/conf/dev-feed/settings.py"))
