"""Build starts and results from the metadata returned by fly."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from dev_feed.atom import ID_PREFIX, Entry, build_feed
from dev_feed.cli import Cli, CliError
from dev_feed.config import ConcourseConfig, settings
from dev_feed.feeds import Feeds
from dev_feed.store import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS concourse_build_events (
    source TEXT NOT NULL, build_id INTEGER NOT NULL, state TEXT NOT NULL, published TEXT NOT NULL,
    team TEXT NOT NULL, pipeline TEXT NOT NULL, job TEXT NOT NULL, name TEXT NOT NULL, instanced INTEGER NOT NULL,
    author TEXT NOT NULL,
    PRIMARY KEY (source, build_id, state)
);
CREATE INDEX IF NOT EXISTS concourse_build_scope ON concourse_build_events (source, team, pipeline, job, name);
"""

RESULTS = {"succeeded", "failed", "errored", "aborted"}


@dataclass(frozen=True)
class BuildEvent:
    source: str
    build_id: int
    state: str
    published: str
    team: str
    pipeline: str
    job: str
    name: str
    instanced: bool
    author: str

    def entry(self, origin: str, site: str) -> Entry:
        url = f"{origin}/builds/{self.build_id}"
        subject = "/".join(part for part in (self.team, self.pipeline, self.job) if part)
        label = f"{subject} #{self.name}" if subject else f"Build #{self.build_id}"
        terms = ["host:concourse", "type:run", f"state:{self.state}", f"run:{url}"]
        terms.extend(
            f"{kind}:{value}"
            for kind, value in (
                ("team", self.team),
                ("pipeline", self.pipeline),
                ("job", self.job),
                ("author", self.author),
            )
            if value
        )
        phase = "1-started" if self.state == "started" else f"2-{self.state}"
        return Entry(
            id=f"{ID_PREFIX}concourse/{site}/builds/{self.build_id}/{phase}",
            title=f"[{label}] {self.state}",
            published=self.published,
            author_name=self.author or "Concourse",
            url=url,
            subject_title=label,
            subject_url=url,
            content="",
            terms=terms,
            attributes={
                "host": "concourse",
                "type": "run",
                "state": self.state,
                "run": self.build_id,
                "team": self.team,
                "pipeline": self.pipeline,
                "job": self.job,
                "author": self.author,
            },
        )


def build_events(source: str, build: dict) -> list[BuildEvent]:
    times = {"started": build.get("start_time")}
    status = build["status"]
    if status in RESULTS:
        times[status] = build.get("end_time")
    return [
        BuildEvent(
            source=source,
            build_id=build["id"],
            state=state,
            published=datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            team=build["team_name"],
            pipeline=build.get("pipeline_name", ""),
            job=build.get("job_name", ""),
            name=build["name"],
            instanced=bool(build.get("pipeline_instance_vars")),
            author=build.get("created_by") or "",
        )
        for state, timestamp in times.items()
        if timestamp
    ]


class ConcourseService:
    def __init__(self, config: ConcourseConfig, cli: Cli, store: Store, feeds: Feeds) -> None:
        self.origin = str(config.url).rstrip("/")
        self.site = urlsplit(self.origin).netloc
        self.source = f"{self.origin} ({config.target})"
        self.fly = ["fly", "--target", config.target]
        self.cli = cli
        self.store = store
        self.feeds = feeds
        store.create_tables(SCHEMA, ("concourse_build_events",))

    def pipeline(self, team: str, pipeline: str) -> bytes:
        path = f"/teams/{team}/pipelines/{pipeline}"
        return self._serve(
            path,
            f"Builds in {team}/{pipeline}",
            "team=? AND pipeline=? AND instanced=0",
            (team, pipeline),
            ["builds", "--team", team, "--pipeline", pipeline, "--json", "--count", str(settings.feed_max)],
        )

    def job(self, team: str, pipeline: str, job: str) -> bytes:
        path = f"/teams/{team}/pipelines/{pipeline}/jobs/{job}"
        return self._serve(
            path,
            f"Builds of {team}/{pipeline}/{job}",
            "team=? AND pipeline=? AND job=? AND instanced=0",
            (team, pipeline, job),
            ["builds", "--team", team, "--job", f"{pipeline}/{job}", "--json", "--count", str(settings.feed_max)],
        )

    def job_build(self, team: str, pipeline: str, job: str, name: str) -> bytes:
        path = f"/teams/{team}/pipelines/{pipeline}/jobs/{job}/builds/{name}"
        return self._serve(
            path,
            f"{team}/{pipeline}/{job} #{name}",
            "team=? AND pipeline=? AND job=? AND name=? AND instanced=0",
            (team, pipeline, job, name),
            self._build_command(path),
        )

    def build(self, number: int) -> bytes:
        path = f"/builds/{number}"
        return self._serve(path, f"Build #{number}", "build_id=?", (number,), self._build_command(path))

    def _build_command(self, path: str) -> list[str]:
        # fly curl doesn't propagate curl's exit status. Read the HTTP status from stdout.
        return [
            "curl",
            f"/api/v1{path}",
            "--",
            "--silent",
            "--show-error",
            "--max-time",
            str(self.cli.timeout),
            "--write-out",
            r"\n%{http_code}",
        ]

    def _refresh(self, command: list[str]) -> None:
        args = self.fly + command
        try:
            output = self.cli.run(args)
        except CliError as error:
            if str(error).endswith(("pipeline not found", "pipeline/job not found")):
                error.not_found = True
            raise
        single = command[0] == "curl"
        if single:
            output, _, status = output.rstrip().rpartition("\n")
            if status != "200":
                message = f"HTTP {status}" if status and status != "000" else "no HTTP response"
                raise CliError(args, message)
        try:
            data = json.loads(output)
            if not isinstance(data, dict if single else list):
                raise ValueError
            builds = [data] if single else data
            events = [event for build in builds for event in build_events(self.source, build)]
        except (ValueError, TypeError, KeyError, OverflowError, OSError):
            raise CliError(args, "expected JSON build metadata") from None
        with self.store.transaction():
            self.store.insert("concourse_build_events", events)

    def _serve(self, path: str, title: str, where: str, params: tuple, command: list[str]) -> bytes:
        def entries() -> list[Entry]:
            events = self.store.select(
                BuildEvent,
                f"SELECT * FROM concourse_build_events WHERE source=? AND {where} "
                "ORDER BY published DESC, build_id DESC, (state = 'started') LIMIT ?",
                (self.source, *params, settings.feed_max),
            )
            return [event.entry(self.origin, self.site) for event in events]

        return self.feeds.serve(
            f"concourse:{self.source}",
            (path,),
            lambda: self._refresh(command),
            entries,
            lambda found: build_feed(f"{ID_PREFIX}feed/concourse/{self.site}{path}", title, self.origin + path, found),
        )
