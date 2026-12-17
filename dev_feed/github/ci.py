"""GitHub Actions feeds: a repo's new workflow runs, and one run's progress.

A run's entries are `type:run` (started, waiting, then succeeded / failed /
cancelled / skipped) and `type:job` (one per finished job of the latest attempt). Every entry carries the run's commit,
branch, workflow and trigger."""

from dataclasses import dataclass

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.formats import first_line, iso
from dev_feed.github.api import URL, GitHub
from dev_feed.store import Store

STATES = {
    "success": "succeeded",
    "neutral": "succeeded",
    "failure": "failed",
    "timed_out": "failed",
    "startup_failure": "failed",
    "cancelled": "cancelled",
    "stale": "cancelled",
    "skipped": "skipped",
    "action_required": "waiting",
}


SCHEMA = """
CREATE TABLE IF NOT EXISTS github_run_events (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, run_id INTEGER NOT NULL, run_name TEXT NOT NULL, run_url TEXT NOT NULL,
    type TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL, published TEXT NOT NULL, url TEXT NOT NULL,
    title TEXT NOT NULL, content TEXT NOT NULL, commit_url TEXT NOT NULL, branch_url TEXT NOT NULL,
    workflow TEXT NOT NULL, trigger TEXT NOT NULL, pr TEXT NOT NULL, job TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS github_run_events_run ON github_run_events (run_id);
CREATE INDEX IF NOT EXISTS github_run_events_kind ON github_run_events (repo, type, state);
"""


@dataclass(frozen=True)
class RunEvent:
    """An entry of a workflow run's feed: its start, a job finishing, waiting for approval, or its end."""

    id: str
    repo: str
    run_id: int
    run_name: str  # "<workflow> #<run number>"
    run_url: str
    type: str  # run, job
    state: str
    author: str  # who started (or re-ran) it, on the run's start
    published: str
    url: str
    title: str
    content: str
    commit_url: str  # the commit it ran on
    branch_url: str
    workflow: str
    trigger: str  # push, pull_request, workflow_dispatch, schedule, ...
    pr: str = ""  # a PR's own run: the PR
    job: str = ""

    def entry(self) -> Entry:
        terms = ["host:github", f"repo:{URL}{self.repo}", f"run:{self.run_url}", f"commit:{self.commit_url}"]
        terms.append(f"branch:{self.branch_url}")
        terms += [f"pr:{self.pr}"] if self.pr else []
        terms += [f"type:{self.type}", f"state:{self.state}"]
        terms += [f"author:{self.author}"] if self.author else []
        terms += [f"workflow:{self.workflow}", f"trigger:{self.trigger}"]
        terms += [f"job:{self.job}"] if self.job else []
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author,
            url=self.url,
            subject_title=self.run_name,
            subject_url=self.run_url,
            content=self.content,
            terms=terms,
            attributes={
                "host": "github",
                "repo": self.repo,
                "run": self.run_id,
                "type": self.type,
                "state": self.state,
                "author": self.author,
                "author-name": self.author,
                "workflow": self.workflow,
                "trigger": self.trigger,
                "job": self.job,
            },
        )


def _event(run: dict, type_: str, key: str, published: str, title: str, state: str, **fields: str) -> RunEvent:
    repo = run["repository"]["full_name"]
    name = f"{run['name']} #{run['run_number']}"
    pr = f"{URL}{repo}/pull/{run['pull_requests'][0]['number']}" if run.get("pull_requests") else ""
    return RunEvent(
        id=f"{ID_PREFIX}github/{repo}/{run['id']}/{type_}/{key}",
        repo=repo,
        run_id=run["id"],
        run_name=name,
        run_url=run["html_url"],
        type=type_,
        state=state,
        published=iso(published),
        title=f"[{repo.split('/')[-1]} {name}] {title}",
        commit_url=f"{URL}{repo}/commit/{run['head_sha']}",
        branch_url=f"{URL}{repo}/tree/{run['head_branch']}",
        workflow=run["name"],
        trigger=run["event"],
        pr=pr,
        **{"author": "", "url": run["html_url"], "content": "", **fields},
    )


def started_event(run: dict) -> RunEvent:
    actor = (run.get("triggering_actor") or run.get("actor") or {}).get("login", "")
    return _event(
        run,
        "run",
        f"started/{run['run_attempt']}",
        run.get("run_started_at") or run["created_at"],
        f"{actor} started a run on {run['head_branch']} at {run['head_sha'][:7]} ({run['event']})",
        "started",
        content=first_line((run.get("head_commit") or {}).get("message", "")),
        author=actor,
    )


def run_events(run: dict, jobs: list[dict]) -> list[RunEvent]:
    """A run's start, each finished job of its latest attempt, waiting for an approval, and its end."""
    attempt = run["run_attempt"]
    events = [started_event(run)]
    for job in jobs:
        if job["status"] == "completed" and job.get("conclusion"):
            state = STATES.get(job["conclusion"], job["conclusion"])
            events.append(
                _event(
                    run,
                    "job",
                    f"job/{job['id']}",
                    job["completed_at"] or run["updated_at"],
                    f"{job['name']} {state}",
                    state,
                    job=job["name"],
                    url=job.get("html_url") or run["html_url"],
                )
            )
    if run["status"] == "waiting":
        events.append(_event(run, "run", f"waiting/{attempt}", run["updated_at"], "waiting for approval", "waiting"))
    if run["status"] == "completed" and run.get("conclusion"):
        state = STATES.get(run["conclusion"], run["conclusion"])
        summary = "\n".join(f"{j['name']}: {STATES.get(j['conclusion'], j['conclusion'] or j['status'])}" for j in jobs)
        events.append(_event(run, "run", f"completed/{attempt}", run["updated_at"], state, state, content=summary))
    return sorted(events, key=lambda e: (e.published, e.id))


def completed_id(run: dict) -> str | None:
    """The id of a finished run's last entry, to tell whether it's already stored."""
    if run["status"] != "completed" or not run.get("conclusion"):
        return None
    return run_events(run, [])[-1].id


class GitHubCi:
    def __init__(self, github: GitHub, store: Store) -> None:
        self.github = github
        self.store = store
        store.create_tables(SCHEMA, dated=["github_run_events"])

    def refresh_new_runs(self, repo: str) -> None:
        runs = self.github.get(f"repos/{repo}/actions/runs?per_page=30")["workflow_runs"]
        self.store.insert("github_run_events", [started_event(run) for run in runs])

    def refresh_run(self, repo: str, run_id: int) -> None:
        run = self.github.get(f"repos/{repo}/actions/runs/{run_id}")
        # A finished run that's recorded won't change any more (a re-run is a new attempt, with new entries).
        done = completed_id(run)
        if done and self.store.exists("SELECT 1 FROM github_run_events WHERE id=?", (done,)):
            return
        jobs = self.github.get(f"repos/{repo}/actions/runs/{run_id}/attempts/{run['run_attempt']}/jobs?per_page=100")
        self.store.insert("github_run_events", run_events(run, jobs["jobs"]))

    def entries(self, repo: str, run_id: int, limit: int) -> list[Entry]:
        """One run's progress, newest first."""
        events = self.store.select(
            RunEvent,
            "SELECT * FROM github_run_events WHERE run_id=? AND lower(repo)=lower(?) "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (run_id, repo, limit),
        )
        return [e.entry() for e in events]

    def new_run_entries(self, repo: str, limit: int) -> list[Entry]:
        """The start of each run in a repo, newest first."""
        events = self.store.select(
            RunEvent,
            "SELECT * FROM github_run_events WHERE lower(repo)=lower(?) AND type='run' AND state='started' "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (repo, limit),
        )
        return [e.entry() for e in events]
