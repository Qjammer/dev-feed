# dev-feed

Serves the activity of GitHub and Bitbucket pull requests, branches and CI runs, GitHub issues, Jira issues and sprints,
and Concourse builds as Atom feeds on `http://127.0.0.1:8471/`. A feed is fetched from its host when it's requested, so
the hosts only see requests for what somebody follows. Read-only; it uses the existing `gh`, `bkt` and `fly` logins, and
a read-only Jira API token through `secsh` (below). Python 3.12 with FastAPI under uvicorn, in a `.venv` managed by `uv`.

```bash
make test        # unit tests (recorded fixtures, no network), through uv
make lint        # ruff (lint and format check) and ty (types)
make format      # apply ruff's fixes and formatting
make serve       # a server in the foreground on port 8472 (PORT=…), state in ~/.cache/dev-feed-serve (DEV_FEED_HOME=…)
make install     # uv sync, then the systemd user socket on 127.0.0.1:8471; the first request starts the server
make uninstall   # remove the units (keeps ~/.cache/dev-feed)
make status      # socket and server
make logs        # journal of the server: one line per request and per refresh
```

## Configuration

Settings live in a Python file at `~/.config/dev-feed/settings.py` (`$XDG_CONFIG_HOME/dev-feed/settings.py`); set
`DEV_FEED_SETTINGS` to use another path. Without a file the defaults apply: GitHub enabled, port 8471, state in
`$XDG_CACHE_HOME/dev-feed` (or `~/.cache/dev-feed`). A settings file looks like:

```python
# ~/.config/dev-feed/settings.py
from dev_feed.config import BitbucketConfig, ConcourseConfig, GitHubConfig, JiraConfig, Settings

settings = Settings(
    providers=[
        GitHubConfig(),
        BitbucketConfig(),
        ConcourseConfig(url="https://concourse.devcouncil.org", target="homelab"),
        JiraConfig(
            site="example.atlassian.net",
            cloud_id="…",  # api.atlassian.com/ex/jira/<cloud id>
            email="you@example.com",
        ),
    ],
)
```

`providers` is the list of enabled provider instances; a kind can appear more than once (for example, one
`GitHubConfig` per account). Omitting one disables it (a disabled provider has no routes, and its URLs get the
server's "not a dev-feed feed" 404):

| provider | needs |
|---|---|
| `GitHubConfig()` | a `gh` login |
| `BitbucketConfig()` | a `bkt` login |
| `ConcourseConfig(url=…, target=…)` | an existing `fly` target for that URL, and `curl` for individual builds |
| `JiraConfig(site=…, cloud_id=…, email=…)` | `DEV_FEED_JIRA_TOKEN` in the environment and `secsh` (below) |

Settings not written in the file use their defaults; the available fields and their defaults are in
`dev_feed/config.py` (port, cache time, idle exit, feed sizes, timeouts, and `JiraConfig`'s `ignored_fields`).
`DEV_FEED_HOME` overrides the state directory.

Credentials never go in the settings file. GitHub, Bitbucket and Concourse use the `gh`, `bkt` and `fly` CLI logins.
Jira needs `DEV_FEED_JIRA_TOKEN`, the `secsh` reference of its read-only API token, e.g. `local:<item>.<field>`.

## Feeds

A feed's URL is the thing's own URL with `https://` replaced by `http://127.0.0.1:8471/`:

| feed | URL | entries |
|---|---|---|
| one PR | `http://127.0.0.1:8471/github.com/example/reports/pull/63`<br>`http://127.0.0.1:8471/bitbucket.org/example-team/app/pull-requests/818` | everything on the PR: its opening, comments, inline comments, reviews, reviewers added and removed, pushes, CI results, merge, close, reopen |
| new PRs in a repo | the repo's URL + `/pr/new`, e.g. `http://127.0.0.1:8471/github.com/example/reports/pr/new` | the opening of each PR, newest first |
| new review requests in a repo | the repo's URL + `/pr-reviewers/new` | each reviewer requested on any of its PRs, at creation or later |
| one branch | the branch's URL: `http://127.0.0.1:8471/github.com/example/reports/tree/main`, `http://127.0.0.1:8471/bitbucket.org/example-team/app/branch/master` | one entry per push, merge or force push, with the commits it added (and removed) |
| new CI runs in a repo | `http://127.0.0.1:8471/github.com/example/reports/actions/new`, `http://127.0.0.1:8471/bitbucket.org/example-team/ci/pipelines/new` | each run's start: workflow, branch, commit, trigger and who started it |
| one CI run | the run's URL: `http://127.0.0.1:8471/github.com/example/reports/actions/runs/44485725949`, `http://127.0.0.1:8471/bitbucket.org/example-team/ci/pipelines/results/6866` | its start, each job or step finishing, waiting for approval (GitHub) or paused at manual steps (Bitbucket), and its end |
| one GitHub issue | the issue's URL: `http://127.0.0.1:8471/github.com/example/project/issues/701` | its opening, comments, labels and assignees added and removed, renames, close (with its reason) and reopen, and references from PRs and commits |
| new GitHub issues in a repo | the repo's URL + `/issues/new`: `http://127.0.0.1:8471/github.com/example/project/issues/new` | the opening of each issue, newest first (not PRs: they're in `/pr/new`) |
| one Jira issue or epic | `http://127.0.0.1:8471/example.atlassian.net/browse/PROJ-123` | its creation, comments and field changes; for an epic, also each issue added to it (moved under it, or created in it) |
| new issues in a project | the project's URL + `/issue/new`: `http://127.0.0.1:8471/example.atlassian.net/browse/PROJ/issue/new` | the creation of each issue, of every type (filter epics with `issuetype:Epic`) |
| new sprints in a project | the project's URL + `/sprint/new` | the creation of each sprint |
| one sprint | `http://127.0.0.1:8471/example.atlassian.net/sprint/42`: the sprint id, the number at the end of its ARI | its creation, start and completion, and each issue added to it |
| Concourse pipeline or job | `http://127.0.0.1:8471/concourse.devcouncil.org/teams/main/pipelines/vaultwarden`, or append `/jobs/deploy` for a job | starts and results of recent builds |
| one Concourse build | append `/builds/4.1` to the job URL for a job build or rerun; or use `http://127.0.0.1:8471/concourse.devcouncil.org/builds/372` with the global build ID | its start and result |

The server's OpenAPI document lists every feed endpoint with its parameters and responses:
http://127.0.0.1:8471/openapi.json (browsable at http://127.0.0.1:8471/docs).

Discovery goes through the `/new` feeds; once something is found there, everything else about it is in its own feed.
An issue leaving an epic or a sprint is only in that issue's own feed: Jira's search can't find issues that are no
longer under them. Any repo or project the logins can read is served; any other path, and a PR or issue the host
doesn't know (or the logins can't see), is a 404. So is a PR's number under `/issues/` (its feed is `/pull/<n>`).

A request refreshes the feed from its host unless it was refreshed in the last minute. An unchanged PR costs one
call (plus one for CI while it's open), a changed one 2–5; each `/new` feed costs one call (one per sprint board for
`/sprint/new`). A branch is one call, plus one or two per new push (the first request on GitHub compares the last 10
pushes, a few seconds). A CI run is two calls until it finishes, one after. A GitHub issue is two calls, changed or
not: references from PRs and commits don't change the issue, so every refresh reads its timeline, from the page of the
last item seen (one more call per 100 new items; the first request reads it all). A Jira issue is one call (two for an
epic), a sprint two.

GitHub lists each update of a branch with who made it, so a branch entry is exactly one push. Bitbucket keeps no push
history: a branch entry there is the branch's move between two refreshes (several pushes in between become one), has
no pusher (only the commits' authors), and the feed starts at its first request.

Feeds have an `ETag` and answer `304 Not Modified` to it. If the host fails, the last stored feed is served (or a `502` when there is none);
a rate limit backs that host off for 15 minutes, doubling up to 2 hours.

Jira is called with `curl` through `secsh`, which puts the API token named by `DEV_FEED_JIRA_TOKEN` (a read-only
scoped token with `read:jira-work`, `read:board-scope:jira-software`, `read:sprint:jira-software` and
`read:project:jira`) in curl's environment for that one call; dev-feed never holds it. When the token expires, Jira
feeds answer from what's stored, or `502`, until it's replaced in the store `secsh` reads.

The server is bound to 127.0.0.1. It exits after 15 minutes without requests; the socket starts it again on the next one.

## Following from an opencode session

With the [opencode-feeds](https://github.com/Qjammer/opencode-feeds) plugin (v0.0.1 or later):

```
feed_subscribe url="http://127.0.0.1:8471/github.com/example/reports/pull/63" every="5m"
```

That delivers everything on the PR, my own actions included (I may close or merge it myself, and the session should
know). To narrow it, `categories` filters on the entries' category terms (below):
`[["type:ci", "state:failed"], ["type:review", "author:grace"]]` delivers only failed CI and
grace's reviews, `/pr-reviewers/new` with `[["reviewer:alice"]]` the PRs that ask for alice's
review, and a Jira issue's feed with `[["field:status"]]` only its status changes. The logins and account ids to
filter on are the ones the hosts show for the people involved.

## Entries

- `id`: `tag:dev-feed,2026:…`, stable: fetching again never changes or duplicates it, and an entry has the same id in
  a `/new` feed and in the feed of the thing it's about.
- `title`: `[<what the feed follows>] <who> <what happened>`, e.g. `[reports#22] grace approved`,
  `[reports@main] bob merged 4 commits`; `published` = `updated` = when it happened on the host.
- `link rel="alternate"`: the event itself (comment, review, commit comparison, failing check, run);
  `link rel="related"`: what the feed follows (the PR, branch, run, issue or sprint), with its title.
- `content type="text"`: a comment's or review's body, the commits pushed, each check's or job's result, or an issue's
  description.
- `category` terms, which subscriptions filter on: every entry has `host:<github | bitbucket | jira>`, `type:<type>`,
  `state:<state>` (when there is one) and `author:<author>` (when the host says who); the others depend on what the
  entry is about (below).
- `<df:event xmlns:df="urn:dev-feed:1">`: the entry's details as attributes, `host type state author author-name`
  plus those of its kind (below); empty ones are left out.

### PRs

Terms `repo:<repository URL>` (e.g. `repo:https://github.com/example/reports`), `pr:<PR URL>`, and
`reviewer:<login or uuid>` on reviewer entries (`reviewer:<org>/<team>` for a GitHub team). `author:` is the GitHub
login, the Bitbucket user uuid with its braces, or `github-actions` / `pipelines` for CI results. Attributes `repo pr`
(the PR's number), `path line` (inline comments), `sha before commits removed force` (pushes), `sha` (CI results),
`reviewer` (reviewer entries).

Types: `pr` (state `opened`, `merged`, `closed` or `reopened`; a declined or superseded Bitbucket PR is `closed`),
`comment`, `inline_comment`, `review` (state `approved`, `changes_requested`, `commented`, `dismissed`), `reviewer`
(state `added` or `removed`), `push` (one push to the PR's source branch, state `pushed` or `forced`; its content lists
the commits added (`+`) and removed (`-`)), `ci` (state `succeeded` or `failed`). On GitHub a PR's pushes come from
its source branch's activity, with the pusher; on Bitbucket from the PR's activity (no removed commits).

On Bitbucket a reviewer entry's author is the PR's author: the activity doesn't say who changed the reviewers.

### Branches

Terms `repo:` and `branch:<branch URL>`. Attributes `repo branch sha before commits removed force`. Type `push`, with
state `pushed`, `merged`, `forced`, `created` or `deleted`; its content lists the commits added (`+`) and removed
(`-`).

### CI runs

Terms `repo:`, `run:<run URL>`, `commit:<commit URL>` (the commit the run ran on), `branch:<branch URL>`, `pr:<PR URL>`
for a PR's own run, `workflow:<name>` (on Bitbucket the pipeline's selector, e.g. `workflow:branches: main`),
`trigger:<event>` (`push`, `pull_request`, `workflow_dispatch`, `schedule`, …) and, on job entries, `job:<name>`.
Attributes `repo run` (the run's id, or the pipeline's build number) `workflow trigger job`. Types: `run` (state
`started`, `waiting`, `paused`, then `succeeded`, `failed`, `cancelled` or `skipped`) and `job` (one per finished job
or Bitbucket step, same end states). A GitHub re-run is a new attempt of the same run: it starts again in the same
feed.

### GitHub issues

Terms `repo:`, `issue:<issue URL>`, `reason:<reason>` on closes, `label:<name>` on label entries, `assignee:<login>` on
assignee entries, and on references `pr:<PR URL>` or `commit:<commit URL>`. Attributes `repo issue` (the issue's
number) `reason label assignee` and `sha` (a commit reference). Types: `issue` (state `opened`, its content the
description; `closed`, with the reason as GitHub gives it, `completed` (also when GitHub gives none), `not_planned`,
`duplicate`, ...; `reopened`; `renamed`, its content the old and new titles), `comment`, `label` (state `added` or
`removed`), `assignee` (state `added` or `removed`), `reference` (a PR or commit that mentions the issue; the link is
the PR or commit). References from other issues, mentions and subscriptions aren't entries.

### Jira

Terms `project:<KEY>`, `issue:<issue URL>` (the issue the entry is about: the feed's own, or the one added to an epic
or sprint), `sprint:<id>` (sprint feeds), and when they apply `issuetype:<name>`, `parent:<key>`, `field:<name>`,
`status:<new status>` and `sprint:<id>` (an issue moved into a sprint). `author:` is the Atlassian account id (none for
a sprint starting or completing: Jira doesn't say who). Attributes `project`, `issue` (the issue's key, in issue
feeds) or `sprint` (the sprint's id, in sprint feeds), and `issuetype parent field status sprint` when they apply.
Types: `issue` (state `created`; `changed`, one entry per field change; `added`, an issue added to the epic or sprint
whose feed it is in), `comment`, `sprint` (state `created`, `started`, `completed`). Rank changes aren't entries
(`JIRA_IGNORED_FIELDS`).

### Concourse

Each refresh makes one read-only `fly` call: `fly builds --json` for a pipeline or job, or `fly curl` for an individual
build. Pipeline and job history is collected from the most recent `feed_max` builds at each refresh. Instanced pipelines
aren't supported by name; an individual build can still be followed by its global ID. For an HTTP Concourse origin,
replace `http://` the same way as `https://` when forming the local feed URL.

Entries have type `run` and state `started`, `succeeded`, `failed`, `errored` or `aborted`. Pending builds have no start
entry until they start; an aborted build with an end time still gets a result. Event IDs are the same across the
pipeline, job and build feeds, and a rerun has its own build ID. Terms include `run:<build URL>`, `team:<name>`,
`pipeline:<name>` and `job:<name>` where available, plus `author:<user>` if Concourse records who started it.

## State

`$XDG_CACHE_HOME/dev-feed/state.sqlite3`, by default `~/.cache/dev-feed/state.sqlite3` (or `$DEV_FEED_HOME`), with
tables per provider and kind of feed (`github_pr_events`, `github_issue_events`, `bitbucket_pushes`,
`jira_sprint_events`, ...): every entry seen (kept 90 days), each PR's, Bitbucket branch's, issue's and sprint's last
refresh (what changed, a PR's heads for grouping pushes, its last CI result, a GitHub issue's timeline items read), and
per-host backoff. Each feed module creates its own tables.
