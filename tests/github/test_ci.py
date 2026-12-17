import tempfile
import unittest
from pathlib import Path

from dev_feed.github import ci as github_ci
from dev_feed.github.api import GitHub
from dev_feed.github.ci import GitHubCi
from dev_feed.store import Store
from tests.helpers import FakeCli, fixture

REPORTS = "Example-Org/reports"


class GitHubRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow_run = fixture("github/run_main.json")
        self.jobs = fixture("github/run_main_jobs.json")["jobs"]

    def test_started(self) -> None:
        event = github_ci.started_event(self.workflow_run)

        actor = self.workflow_run["triggering_actor"]["login"]
        self.assertEqual((event.type, event.state, event.author), ("run", "started", actor))
        self.assertEqual(event.run_name, f"Pipeline #{self.workflow_run['run_number']}")
        self.assertEqual(
            event.title,
            f"[reports Pipeline #{self.workflow_run['run_number']}] {actor} "
            f"started a run on main at {self.workflow_run['head_sha'][:7]} (push)",
        )
        self.assertEqual(event.id, f"tag:dev-feed,2026:github/{REPORTS}/{self.workflow_run['id']}/run/started/1")
        self.assertEqual(
            event.entry().terms,
            [
                "host:github",
                f"repo:https://github.com/{REPORTS}",
                f"run:{self.workflow_run['html_url']}",
                f"commit:https://github.com/{REPORTS}/commit/{self.workflow_run['head_sha']}",
                f"branch:https://github.com/{REPORTS}/tree/main",
                "type:run",
                "state:started",
                f"author:{actor}",
                "workflow:Pipeline",
                "trigger:push",
            ],
        )

    def test_jobs_and_completion(self) -> None:
        events = github_ci.run_events(self.workflow_run, self.jobs)

        jobs = [e for e in events if e.type == "job"]
        self.assertEqual(
            [(e.job, e.state) for e in jobs][:3],
            [(j["name"], "succeeded") for j in sorted(self.jobs, key=lambda j: (j["completed_at"], j["id"]))][:3],
        )
        deploy = next(e for e in jobs if e.job == "Synthetic text 515")
        self.assertEqual(
            deploy.title,
            f"[reports Pipeline #{self.workflow_run['run_number']}] Synthetic text 515 succeeded",
        )
        self.assertEqual(deploy.author, "")
        self.assertIn("job:Synthetic text 515", deploy.entry().terms)
        done = [e for e in events if e.type == "run" and e.state != "started"]
        self.assertEqual([e.state for e in done], ["succeeded"])
        self.assertTrue(done[0].id.endswith("/run/completed/1"))
        self.assertIn("Synthetic text 515: succeeded", done[0].content)

    def test_running_jobs_and_runs_have_no_entry_yet(self) -> None:
        running = dict(self.workflow_run, status="in_progress", conclusion=None)
        jobs = [dict(self.jobs[0], status="in_progress", conclusion=None, completed_at=None), *self.jobs[1:]]

        events = github_ci.run_events(running, jobs)

        self.assertEqual([e.state for e in events if e.type == "run"], ["started"])
        self.assertEqual(len([e for e in events if e.type == "job"]), len(self.jobs) - 1)

    def test_waiting_for_an_approval(self) -> None:
        events = github_ci.run_events(dict(self.workflow_run, status="waiting", conclusion=None), [])

        self.assertIn(("run", "waiting"), [(e.type, e.state) for e in events])

    def test_a_pr_run_names_its_pr_and_a_rerun_starts_again(self) -> None:
        runs = fixture("github/runs_api_reports.json")["workflow_runs"]
        pr_run = next(r for r in runs if r["pull_requests"])
        rerun = next(r for r in runs if r["run_attempt"] > 1)

        pr = f"https://github.com/{REPORTS}/pull/{pr_run['pull_requests'][0]['number']}"
        self.assertEqual(github_ci.started_event(pr_run).pr, pr)
        self.assertIn(f"pr:{pr}", github_ci.started_event(pr_run).entry().terms)
        self.assertTrue(github_ci.started_event(rerun).id.endswith(f"/run/started/{rerun['run_attempt']}"))
        self.assertEqual([e.state for e in github_ci.run_events(rerun, []) if e.type == "run"], ["started", "failed"])


class GitHubCiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_a_finished_run_is_one_call_once_recorded(self) -> None:
        run = fixture("github/run_main.json")
        cli = FakeCli(
            {
                f"/actions/runs/{run['id']}/attempts/1/jobs": fixture("github/run_main_jobs.json"),
                f"/actions/runs/{run['id']}": run,
            }
        )
        ci = GitHubCi(GitHub(cli), self.store)

        ci.refresh_run(REPORTS, run["id"])
        ci.refresh_run(REPORTS, run["id"])

        self.assertEqual(len(cli.calls), 2 + 1)
        entries = ci.entries(REPORTS.lower(), run["id"], 100)
        self.assertEqual(len([e for e in entries if e.attributes["type"] == "job"]), 5)

    def test_new_runs(self) -> None:
        cli = FakeCli({"/actions/runs?per_page=30": fixture("github/runs_api_reports.json")})
        ci = GitHubCi(GitHub(cli), self.store)

        ci.refresh_new_runs(REPORTS)

        self.assertEqual(len(ci.new_run_entries(REPORTS, 100)), 6)
        self.assertEqual(ci.new_run_entries("Example-Org/learning", 100), [])
