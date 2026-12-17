"""Bitbucket Pipelines feeds: a repo's new pipelines, and one pipeline's progress.

A pipeline's entries are `type:run` (started, paused at manual
steps, then succeeded / failed / cancelled / skipped) and `type:job` (one per finished step). Every entry carries the
pipeline's commit, branch, selector (as the workflow) and trigger."""

from dataclasses import dataclass

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.bitbucket.api import URL, Bitbucket
from dev_feed.formats import iso
from dev_feed.store import Store

STATES = {
    "SUCCESSFUL": "succeeded",
    "FAILED": "failed",
    "ERROR": "failed",
    "STOPPED": "cancelled",
    "EXPIRED": "cancelled",
    "NOT_RUN": "skipped",
}
FIELDS = [
    "uuid",
    "build_number",
    "run_number",
    "state",
    "target",
    "trigger.name",
    "creator.uuid",
    "creator.display_name",
    "created_on",
    "completed_on",
]


SCHEMA = """
CREATE TABLE IF NOT EXISTS bitbucket_pipeline_events (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, build_number INTEGER NOT NULL, pipeline_name TEXT NOT NULL,
    pipeline_url TEXT NOT NULL, type TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL,
    author_name TEXT NOT NULL, published TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
    commit_url TEXT NOT NULL, branch_url TEXT NOT NULL, workflow TEXT NOT NULL, trigger TEXT NOT NULL,
    pr TEXT NOT NULL, job TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bitbucket_pipeline_events_pipeline ON bitbucket_pipeline_events (repo, build_number);
CREATE INDEX IF NOT EXISTS bitbucket_pipeline_events_kind ON bitbucket_pipeline_events (repo, type, state);
"""


@dataclass(frozen=True)
class PipelineEvent:
    """An entry of a pipeline's feed: its start, a step finishing, a pause at manual steps, or its end."""

    id: str
    repo: str
    build_number: int
    pipeline_name: str  # "pipeline #<build number>"
    pipeline_url: str
    type: str  # run, job
    state: str
    author: str  # who started it (Bitbucket uuid), on the pipeline's start
    author_name: str
    published: str
    title: str
    content: str
    commit_url: str  # the commit it ran on
    branch_url: str
    workflow: str  # the pipeline's selector, e.g. "branches: main"
    trigger: str
    pr: str = ""  # a PR's pipeline: the PR
    job: str = ""  # the step

    def entry(self) -> Entry:
        terms = ["host:bitbucket", f"repo:{URL}{self.repo}", f"run:{self.pipeline_url}", f"commit:{self.commit_url}"]
        terms += [f"branch:{self.branch_url}"] if self.branch_url else []
        terms += [f"pr:{self.pr}"] if self.pr else []
        terms += [f"type:{self.type}", f"state:{self.state}"]
        terms += [f"author:{self.author}"] if self.author else []
        terms += [f"workflow:{self.workflow}", f"trigger:{self.trigger}"]
        terms += [f"job:{self.job}"] if self.job else []
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author_name or self.author,
            url=self.pipeline_url,
            subject_title=self.pipeline_name,
            subject_url=self.pipeline_url,
            content=self.content,
            terms=terms,
            attributes={
                "host": "bitbucket",
                "repo": self.repo,
                "run": self.build_number,
                "type": self.type,
                "state": self.state,
                "author": self.author,
                "author-name": self.author_name,
                "workflow": self.workflow,
                "trigger": self.trigger,
                "job": self.job,
            },
        )


def _event(
    repo: str, pipeline: dict, type_: str, key: str, published: str, title: str, state: str, **fields: str
) -> PipelineEvent:
    target = pipeline["target"]
    number = pipeline["build_number"]
    name = f"pipeline #{number}"
    branch = target.get("ref_name") or target.get("source") or ""
    selector = target.get("selector") or {}
    return PipelineEvent(
        id=f"{ID_PREFIX}bitbucket/{repo}/{number}/{type_}/{key}",
        repo=repo,
        build_number=number,
        pipeline_name=name,
        pipeline_url=f"{URL}{repo}/pipelines/results/{number}",
        type=type_,
        state=state,
        published=iso(published),
        title=f"[{repo.split('/')[-1]} {name}] {title}",
        commit_url=f"{URL}{repo}/commits/{target['commit']['hash']}",
        branch_url=f"{URL}{repo}/branch/{branch}" if branch else "",
        workflow=f"{selector['type']}: {selector['pattern']}"
        if selector.get("pattern")
        else selector.get("type", "default"),
        trigger=pipeline["trigger"]["name"].lower(),
        pr=f"{URL}{repo}/pull-requests/{target['pullrequest']['id']}" if target.get("pullrequest") else "",
        **{"author": "", "author_name": "", "content": "", **fields},
    )


def started_event(repo: str, pipeline: dict) -> PipelineEvent:
    creator = pipeline.get("creator") or {}
    target = pipeline["target"]
    branch = target.get("ref_name") or target.get("source") or "?"
    trigger = pipeline["trigger"]["name"].lower()
    name = creator.get("display_name", "")
    return _event(
        repo,
        pipeline,
        "run",
        f"started/{pipeline.get('run_number', 1)}",
        pipeline["created_on"],
        f"{name or 'someone'} started a run on {branch} at {target['commit']['hash'][:7]} ({trigger})",
        "started",
        author=creator.get("uuid", ""),
        author_name=name,
        content=(target.get("pullrequest") or {}).get("title", ""),
    )


def run_events(repo: str, pipeline: dict, steps: list[dict]) -> list[PipelineEvent]:
    """A pipeline's start, each finished step, a pause at manual steps, and its end."""
    run = pipeline.get("run_number", 1)
    events = [started_event(repo, pipeline)]
    finished = [s for s in steps if s["state"]["name"] == "COMPLETED" and s["state"].get("result")]
    for step in finished:
        state = STATES.get(step["state"]["result"]["name"], step["state"]["result"]["name"].lower())
        events.append(
            _event(
                repo,
                pipeline,
                "job",
                f"step/{run}/{step['uuid'].strip('{}')}",
                step["completed_on"],
                f"{step['name']} {state}",
                state,
                job=step["name"],
            )
        )
    if (pipeline["state"].get("stage") or {}).get("name") == "PAUSED":
        waiting = [s["name"] for s in steps if (s["state"].get("stage") or {}).get("name") == "PAUSED"]
        last = max([s["completed_on"] for s in finished] or [pipeline["created_on"]])
        events.append(
            _event(
                repo,
                pipeline,
                "run",
                f"paused/{run}/{len(finished)}",
                last,
                f"paused: {', '.join(waiting)} wait{'s' if len(waiting) == 1 else ''} to be started",
                "paused",
                content="\n".join(f"waiting: {name}" for name in waiting),
            )
        )
    result = pipeline["state"].get("result")
    if pipeline["state"]["name"] == "COMPLETED" and result:
        state = STATES.get(result["name"], result["name"].lower())
        summary = "\n".join(f"{s['name']}: {STATES.get(s['state']['result']['name'], '')}" for s in finished)
        events.append(
            _event(
                repo,
                pipeline,
                "run",
                f"completed/{run}",
                pipeline.get("completed_on") or pipeline["created_on"],
                state,
                state,
                content=summary,
            )
        )
    return sorted(events, key=lambda e: (e.published, e.id))


def completed_id(repo: str, pipeline: dict) -> str | None:
    """The id of a finished pipeline's last entry, to tell whether it's already stored."""
    if pipeline["state"]["name"] != "COMPLETED" or not pipeline["state"].get("result"):
        return None
    return run_events(repo, pipeline, [])[-1].id


class BitbucketCi:
    def __init__(self, bitbucket: Bitbucket, store: Store) -> None:
        self.bitbucket = bitbucket
        self.store = store
        store.create_tables(SCHEMA, dated=["bitbucket_pipeline_events"])

    def refresh_new_runs(self, repo: str) -> None:
        page = self.bitbucket.get(
            f"/repositories/{repo}/pipelines",
            "sort=-created_on",
            "pagelen=30",
            "fields=" + ",".join("values." + f for f in FIELDS),
        )
        self.store.insert("bitbucket_pipeline_events", [started_event(repo, p) for p in page.get("values", [])])

    def refresh_run(self, repo: str, number: int) -> None:
        pipeline = self.bitbucket.get(f"/repositories/{repo}/pipelines/{number}", "fields=" + ",".join(FIELDS))
        # A finished pipeline that's recorded won't change any more.
        done = completed_id(repo, pipeline)
        if done and self.store.exists("SELECT 1 FROM bitbucket_pipeline_events WHERE id=?", (done,)):
            return
        steps = self.bitbucket.get_all(
            f"/repositories/{repo}/pipelines/{number}/steps/",
            "pagelen=100",
            "fields=values.uuid,values.name,values.state,values.started_on,values.completed_on,next",
        )
        self.store.insert("bitbucket_pipeline_events", run_events(repo, pipeline, steps))

    def entries(self, repo: str, number: int, limit: int) -> list[Entry]:
        """One pipeline's progress, newest first."""
        events = self.store.select(
            PipelineEvent,
            "SELECT * FROM bitbucket_pipeline_events WHERE lower(repo)=lower(?) AND build_number=? "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (repo, number, limit),
        )
        return [e.entry() for e in events]

    def new_run_entries(self, repo: str, limit: int) -> list[Entry]:
        """The start of each pipeline in a repo, newest first."""
        events = self.store.select(
            PipelineEvent,
            "SELECT * FROM bitbucket_pipeline_events WHERE lower(repo)=lower(?) AND type='run' AND state='started' "
            "ORDER BY published DESC, id DESC LIMIT ?",
            (repo, limit),
        )
        return [e.entry() for e in events]
