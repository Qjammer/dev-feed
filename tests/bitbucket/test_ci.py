import tempfile
import unittest
from pathlib import Path

from dev_feed.bitbucket import ci as bitbucket_ci
from dev_feed.bitbucket.api import Bitbucket
from dev_feed.bitbucket.ci import BitbucketCi
from dev_feed.store import Store
from tests.helpers import FakeCli, fixture

ORGS = "example-team/example-pipelines"


class BitbucketRunTest(unittest.TestCase):
    def test_a_main_pipeline_with_manual_production_steps(self) -> None:
        pipeline = fixture("bitbucket/pipeline_6866.json")

        events = bitbucket_ci.run_events(ORGS, pipeline, fixture("bitbucket/pipeline_6866_steps.json")["values"])

        started = events[0]
        self.assertEqual((started.type, started.state, started.author_name), ("run", "started", "Alice Example"))
        self.assertEqual(
            started.title,
            "[example-pipelines pipeline #6866] Alice Example started a run on main at 10f4591 (push)",
        )
        self.assertEqual(
            started.entry().terms,
            [
                "host:bitbucket",
                f"repo:https://bitbucket.org/{ORGS}",
                f"run:https://bitbucket.org/{ORGS}/pipelines/results/6866",
                f"commit:https://bitbucket.org/{ORGS}/commits/10f4591955d5eb79795c318389391006dd062852",
                f"branch:https://bitbucket.org/{ORGS}/branch/main",
                "type:run",
                "state:started",
                f"author:{started.author}",
                "workflow:branches: main",
                "trigger:push",
            ],
        )
        steps = [(e.job, e.state) for e in events if e.type == "job"]
        self.assertIn(("Synthetic text 355", "succeeded"), steps)
        self.assertEqual(len(steps), 10)
        self.assertEqual([e.state for e in events if e.type == "run"], ["started", "succeeded"])

    def test_a_pr_pipeline_paused_at_a_manual_step(self) -> None:
        pipeline = fixture("bitbucket/pipeline_paused.json")

        events = bitbucket_ci.run_events(ORGS, pipeline, fixture("bitbucket/pipeline_paused_steps.json")["values"])

        self.assertEqual(events[0].pr, f"https://bitbucket.org/{ORGS}/pull-requests/1542")
        self.assertEqual(events[0].branch_url, f"https://bitbucket.org/{ORGS}/branch/synthetic-branch-2")
        paused = [e for e in events if e.state == "paused"]
        self.assertEqual(len(paused), 1)
        self.assertEqual(
            paused[0].title,
            "[example-pipelines pipeline #6868] paused: Synthetic text 348, Synthetic text 349 wait to be started",
        )
        self.assertEqual(paused[0].published, "2026-11-19T09:05:17Z")
        self.assertEqual(len([e for e in events if e.type == "job"]), 5)

    def test_new_pipelines_are_their_starts(self) -> None:
        events = [bitbucket_ci.started_event(ORGS, p) for p in fixture("bitbucket/pipelines_new.json")["values"]]

        self.assertEqual([e.build_number for e in events], [6869, 6868, 6867, 6866, 6865])
        self.assertTrue(all((e.type, e.state) == ("run", "started") for e in events))


class BitbucketCiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_a_run_and_new_runs(self) -> None:
        cli = FakeCli(
            {
                "/pipelines/6868/steps/": fixture("bitbucket/pipeline_paused_steps.json"),
                "/pipelines/6868": fixture("bitbucket/pipeline_paused.json"),
                "/pipelines": fixture("bitbucket/pipelines_new.json"),
            }
        )
        ci = BitbucketCi(Bitbucket(cli), self.store)

        ci.refresh_run(ORGS, 6868)
        ci.refresh_new_runs(ORGS)

        runs = [e.attributes["state"] for e in ci.entries(ORGS, 6868, 100) if e.attributes["type"] == "run"]
        self.assertEqual(runs, ["paused", "started"])
        self.assertEqual(len(ci.new_run_entries(ORGS, 100)), 5)
