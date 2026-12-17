import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from pydantic import AnyHttpUrl

from dev_feed.app import Activity, create_app
from dev_feed.cli import Cli, CliError
from dev_feed.config import ConcourseConfig, Settings, settings
from dev_feed.service import Services
from dev_feed.store import Store
from tests.helpers import NS

ROOT = "/ci.example.com"
PIPELINE = "/teams/main/pipelines/app.v2"
JOB = PIPELINE + "/jobs/deploy"
BUILD = {
    "id": 372,
    "name": "4.1",
    "status": "failed",
    "team_name": "main",
    "pipeline_name": "app.v2",
    "job_name": "deploy",
    "start_time": 1797500000,
    "end_time": 1797500010,
    "created_by": "alice",
}


class ConcourseTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        store = Store(Path(tmp) / "state.sqlite3")
        self.addCleanup(store.close)
        cli = Cli()
        self.run_fly = self.enterContext(mock.patch.object(cli, "run"))
        config = ConcourseConfig(url=AnyHttpUrl("https://ci.example.com"), target="homelab")
        with mock.patch("dev_feed.service.settings", Settings(providers=[config])):
            services = Services.create(cli, store)
        self.client = self.enterContext(TestClient(create_app(services, Activity())))

    def test_pipeline_job_and_build_feeds_share_entries(self) -> None:
        self.run_fly.side_effect = [
            json.dumps([BUILD, {**BUILD, "id": 373, "job_name": "test", "status": "pending", "start_time": 0}]),
            json.dumps([BUILD]),
            json.dumps(BUILD) + "\n200",
            json.dumps(BUILD) + "\n200",
        ]
        feed_ids = set()
        for path in (PIPELINE, JOB, JOB + "/builds/4.1", "/builds/372"):
            with self.subTest(path=path):
                response = self.client.get(ROOT + path)
                self.assertEqual(response.status_code, 200, response.text)
                root = ET.fromstring(response.content)
                self.assertEqual(
                    [entry.text for entry in root.findall("a:entry/a:id", NS)],
                    [
                        f"tag:dev-feed,2026:concourse/ci.example.com/builds/372/{phase}"
                        for phase in ("2-failed", "1-started")
                    ],
                )
                self.assertIsNotNone(root.find("a:entry/a:category[@term='state:failed']", NS))
                self.assertIsNotNone(root.find("a:entry/a:category[@term='job:deploy']", NS))
                self.assertIsNotNone(root.find("a:entry/a:category[@term='author:alice']", NS))
                self.assertIsNotNone(root.find("a:entry/a:link[@href='https://ci.example.com/builds/372']", NS))
                feed_ids.add(root.findtext("a:id", namespaces=NS))
        self.assertEqual(len(feed_ids), 4)
        self.assertEqual(len(self.run_fly.call_args_list), 4)
        calls = [call.args[0] for call in self.run_fly.call_args_list]
        self.assertEqual(
            calls[0],
            [
                "fly",
                "--target",
                "homelab",
                "builds",
                "--team",
                "main",
                "--pipeline",
                "app.v2",
                "--json",
                "--count",
                str(settings.feed_max),
            ],
        )
        self.assertEqual(calls[1][3:8], ["builds", "--team", "main", "--job", "app.v2/deploy"])
        self.assertEqual(calls[2][3:5], ["curl", "/api/v1" + JOB + "/builds/4.1"])
        self.assertEqual(calls[3][3:5], ["curl", "/api/v1/builds/372"])

    def test_refresh_reports_result_and_uses_cache_on_failure(self) -> None:
        self.run_fly.side_effect = [
            json.dumps([{**BUILD, "status": "started", "end_time": 0}]),
            json.dumps([BUILD]),
            CliError(["fly"], "target is unavailable"),
        ]
        with mock.patch("dev_feed.feeds.settings", Settings(cache_seconds=0)):
            started = self.client.get(ROOT + JOB)
            finished = self.client.get(ROOT + JOB)
            cached = self.client.get(ROOT + JOB, headers={"If-None-Match": finished.headers["etag"]})
        self.assertEqual(started.status_code, 200)
        self.assertNotIn("state:failed", started.text)
        self.assertEqual(finished.status_code, 200)
        self.assertIn("state:started", finished.text)
        self.assertIn("state:failed", finished.text)
        self.assertNotEqual(started.headers["etag"], finished.headers["etag"])
        self.assertEqual(cached.status_code, 304)

    def test_missing_and_unavailable_builds(self) -> None:
        self.run_fly.side_effect = ["\n404", CliError(["fly"], "pipeline/job not found"), "\n000"]
        self.assertEqual(self.client.get(ROOT + "/builds/372").status_code, 404)
        self.assertEqual(self.client.get(ROOT + JOB).status_code, 404)
        self.assertEqual(self.client.get(ROOT + "/builds/373").status_code, 502)
        self.assertEqual(self.client.get(ROOT + JOB + "?vars.branch=main").status_code, 404)
        self.assertEqual(self.run_fly.call_count, 3)
