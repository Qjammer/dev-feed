"""Bitbucket PR feeds: a PR's activity, and a repo's new PRs and review requests."""

import json
from dataclasses import dataclass, field, replace

from dev_feed.atom import ID_PREFIX, Entry
from dev_feed.bitbucket.api import URL, Bitbucket
from dev_feed.formats import first_line, iso, now_iso
from dev_feed.store import Store

STATES = {"OPEN": "open", "MERGED": "merged", "DECLINED": "closed", "SUPERSEDED": "closed"}
ITEM_FIELDS = [
    "id",
    "title",
    "state",
    "created_on",
    "updated_on",
    "comment_count",
    "author.uuid",
    "author.display_name",
    "closed_by.uuid",
    "closed_by.display_name",
    "reviewers.uuid",
    "participants.user.uuid",
    "participants.role",
    "participants.approved",
    "participants.state",
    "source.commit.hash",
    "links.html.href",
    "destination.repository.full_name",
]
LIST_FIELDS = ",".join("values." + f for f in [*ITEM_FIELDS, "description"])

SCHEMA = """
CREATE TABLE IF NOT EXISTS bitbucket_prs (
    repo TEXT NOT NULL, number INTEGER NOT NULL, fingerprint TEXT NOT NULL, commits TEXT NOT NULL,
    ci_state TEXT NOT NULL, refreshed_at TEXT NOT NULL,
    PRIMARY KEY (repo, number)
);
CREATE TABLE IF NOT EXISTS bitbucket_pr_events (
    id TEXT PRIMARY KEY, repo TEXT NOT NULL, number INTEGER NOT NULL, pr_title TEXT NOT NULL, pr_url TEXT NOT NULL,
    type TEXT NOT NULL, state TEXT NOT NULL, author TEXT NOT NULL, author_name TEXT NOT NULL, published TEXT NOT NULL,
    url TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, path TEXT NOT NULL, line INTEGER,
    reviewer TEXT NOT NULL, sha TEXT NOT NULL, commits TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bitbucket_pr_events_pr ON bitbucket_pr_events (repo, number);
CREATE INDEX IF NOT EXISTS bitbucket_pr_events_kind ON bitbucket_pr_events (repo, type, state);
"""


@dataclass(frozen=True)
class Pr:
    """A PR as Bitbucket answers for it."""

    repo: str  # as Bitbucket spells it
    number: int
    title: str
    url: str
    author: str  # Bitbucket uuid
    state: str  # open, merged, closed
    head_sha: str
    # Changes when its activity does: updated_on, state, head, comment count and approvals.
    fingerprint: str = ""

    @property
    def label(self) -> str:
        return f"{self.repo.split('/')[-1]}#{self.number}"


@dataclass(frozen=True)
class PrRefresh:
    """What a PR's previous refresh saw."""

    repo: str
    number: int
    fingerprint: str
    # Every head the PR has had, to tell new pushes apart.
    commits: list[str]
    ci_state: str  # "<head sha>:<result>"
    refreshed_at: str


@dataclass(frozen=True)
class PrEvent:
    """An entry of a PR's feed."""

    id: str
    repo: str
    number: int
    pr_title: str
    pr_url: str
    type: str  # pr, comment, inline_comment, review, reviewer, push, ci
    state: str
    author: str  # Bitbucket uuid
    author_name: str
    published: str
    url: str
    title: str
    content: str = ""
    # An inline comment's file and line.
    path: str = ""
    line: int | None = None
    reviewer: str = ""
    # A push's or a CI result's commit, and the commits a push added.
    sha: str = ""
    commits: list[str] = field(default_factory=list)

    def entry(self) -> Entry:
        terms = ["host:bitbucket", f"repo:{URL}{self.repo}", f"pr:{self.pr_url}", f"type:{self.type}"]
        terms += [f"state:{self.state}"] if self.state else []
        terms += [f"author:{self.author}"] if self.author else []
        terms += [f"reviewer:{self.reviewer}"] if self.reviewer else []
        return Entry(
            id=self.id,
            title=self.title,
            published=self.published,
            author_name=self.author_name or self.author,
            url=self.url,
            subject_title=self.pr_title,
            subject_url=self.pr_url,
            content=self.content,
            terms=terms,
            attributes={
                "host": "bitbucket",
                "repo": self.repo,
                "pr": self.number,
                "type": self.type,
                "state": self.state,
                "author": self.author,
                "author-name": self.author_name,
                "path": self.path,
                "line": self.line,
                "sha": self.sha,
                "commits": " ".join(self.commits),
                "reviewer": self.reviewer,
            },
        )


def pr_from_item(item: dict) -> Pr:
    participants = sorted(
        (p["user"]["uuid"], bool(p.get("approved")), p.get("state") or "") for p in item.get("participants") or []
    )
    head = item["source"]["commit"]["hash"]
    return Pr(
        repo=item["destination"]["repository"]["full_name"],
        number=item["id"],
        title=item["title"],
        url=item["links"]["html"]["href"],
        author=item["author"]["uuid"],
        state=STATES.get(item["state"], "closed"),
        head_sha=head,
        fingerprint=json.dumps([item["updated_on"], item["state"], head, item.get("comment_count"), participants]),
    )


def _event(
    pr: Pr,
    type_: str,
    key: str,
    published: str,
    user: dict,
    url: str,
    verb: str,
    *,
    content: str = "",
    state: str = "",
    path: str = "",
    line: int | None = None,
    reviewer: str = "",
    sha: str = "",
    commits: list[str] | None = None,
) -> PrEvent:
    name = user.get("display_name") or user.get("nickname") or user.get("uuid", "someone")
    return PrEvent(
        id=f"{ID_PREFIX}bitbucket/{pr.repo}/{pr.number}/{type_}/{key}",
        repo=pr.repo,
        number=pr.number,
        pr_title=pr.title,
        pr_url=pr.url,
        type=type_,
        state=state,
        author=user["uuid"],
        author_name=name,
        published=iso(published),
        url=url or pr.url,
        title=f"[{pr.label}] {name} {verb}",
        content=content,
        path=path,
        line=line,
        reviewer=reviewer,
        sha=sha,
        commits=commits or [],
    )


def _push_commits(commits: list[dict], head: str, previous: str) -> list[dict]:
    """Commits from `head` back to (not including) `previous`, in the PR's newest-first commit list."""
    hashes = [c["hash"] for c in commits]
    start = next((i for i, h in enumerate(hashes) if h.startswith(head)), None)
    if start is None:
        return []
    end = next((i for i, h in enumerate(hashes) if previous and h.startswith(previous)), len(hashes))
    return commits[start:end] if end > start else commits[start : start + 1]


def _push_event(pr: Pr, update: dict, previous: str, commits: list[dict]) -> PrEvent:
    head = update["source"]["commit"]["hash"]
    pushed = _push_commits(commits, head, previous)
    user = (pushed[0]["author"].get("user") if pushed else None) or update["author"]
    noun = "commit" if len(pushed) == 1 else "commits"
    count = f"{len(pushed)} {noun}" if pushed else "new commits"
    content = "\n".join(f"{c['hash'][:7]} {first_line(c.get('message', ''))}" for c in pushed) or head
    return _event(
        pr,
        "push",
        head,
        update["date"],
        user,
        f"{URL}{pr.repo}/commits/{head}",
        f"pushed {count}",
        content=content,
        state="pushed",
        sha=head,
        commits=[c["hash"] for c in pushed] or [head],
    )


def opened_event(pr: Pr, item: dict, description: str) -> PrEvent:
    return _event(
        pr,
        "pr",
        f"opened/{pr.number}",
        item["created_on"],
        item["author"],
        pr.url,
        f'opened "{pr.title}"',
        state="opened",
        content=description or "",
    )


def new_pr_events(items: list[dict]) -> list[PrEvent]:
    """The openings of the PRs in a repo's PR listing (for its /pr/new feed)."""
    return [opened_event(pr_from_item(item), item, item.get("description") or "") for item in items]


def reviewer_events(pr: Pr, update: dict) -> list[PrEvent]:
    """Reviewers added to or removed from a PR by one update. Bitbucket doesn't say who changed them: the update's
    author is the PR's author."""
    events = []
    changes = (update.get("changes") or {}).get("reviewers") or {}
    for state, users in (("added", changes.get("added") or []), ("removed", changes.get("removed") or [])):
        for user in users:
            name = user.get("display_name") or user.get("nickname") or user["uuid"]
            change = "added as a reviewer" if state == "added" else "removed from the reviewers"
            event = _event(
                pr,
                "reviewer",
                f"{state}/{user['uuid'].strip('{}')}/{iso(update['date'])}",
                update["date"],
                update["author"],
                pr.url,
                "",
                state=state,
                reviewer=user["uuid"],
            )
            events.append(replace(event, title=f"[{pr.label}] {name} {change}"))
    return events


def repo_reviewer_events(activity: list[dict]) -> list[PrEvent]:
    """Reviewer changes on any PR of a repo, from its `pullrequests/activity`."""
    events = []
    for entry in activity:
        update = entry.get("update")
        if not update or not (update.get("changes") or {}).get("reviewers"):
            continue
        pull = entry["pull_request"]
        pr = Pr(
            repo=update["destination"]["repository"]["full_name"],
            number=pull["id"],
            title=pull["title"],
            url=pull["links"]["html"]["href"],
            author=update["author"]["uuid"],
            state=STATES.get(update["state"], "closed"),
            head_sha=update["source"]["commit"]["hash"],
        )
        events += reviewer_events(pr, update)
    return events


def activity_events(pr: Pr, item: dict, activity: list[dict], commits: list[dict]) -> list[PrEvent]:
    updates = sorted((a["update"] for a in activity if "update" in a), key=lambda u: u["date"])
    description = next((u.get("description") for u in updates if u.get("description")), "")
    events = [opened_event(pr, item, description)]

    previous_state, previous_head = "", ""
    for update in updates:
        events += reviewer_events(pr, update)
        head = update["source"]["commit"]["hash"]
        if previous_head and head != previous_head:  # the first update is the opening, not a push
            events.append(_push_event(pr, update, previous_head, commits))
        state = update["state"]
        if previous_state and state != previous_state:
            closed_by = item.get("closed_by") if state in ("MERGED", "DECLINED") else None
            actor = closed_by or update["author"]
            # Declined and superseded PRs are closed without merging, as on GitHub; the title keeps Bitbucket's word.
            new_state, verb = {
                "MERGED": ("merged", "merged"),
                "DECLINED": ("closed", "declined"),
                "SUPERSEDED": ("closed", "superseded"),
                "OPEN": ("reopened", "reopened"),
            }[state]
            events.append(
                _event(
                    pr, "pr", f"{new_state}/{iso(update['date'])}", update["date"], actor, pr.url, verb, state=new_state
                )
            )
        previous_state, previous_head = state, head

    for entry in activity:
        if "comment" in entry:
            comment = entry["comment"]
            if comment.get("deleted"):
                continue
            inline = comment.get("inline") or {}
            path = inline.get("path")
            body = comment["content"]["raw"]
            url = comment["links"]["html"]["href"]
            if path:
                line = inline.get("to") or inline.get("from")
                where = f"{path.rsplit('/', 1)[-1]}:{line}" if line else path.rsplit("/", 1)[-1]
                events.append(
                    _event(
                        pr,
                        "inline_comment",
                        str(comment["id"]),
                        comment["created_on"],
                        comment["user"],
                        url,
                        f"commented on {where}",
                        content=body,
                        path=path,
                        line=line,
                    )
                )
            else:
                events.append(
                    _event(
                        pr,
                        "comment",
                        str(comment["id"]),
                        comment["created_on"],
                        comment["user"],
                        url,
                        "commented",
                        content=body,
                    )
                )
        for kind, state, verb in (
            ("approval", "approved", "approved"),
            ("changes_request", "changes_requested", "requested changes"),
            ("request_changes", "changes_requested", "requested changes"),
        ):
            if kind in entry:
                review = entry[kind]
                key = f"{review['user']['uuid'].strip('{}')}/{iso(review['date'])}"
                events.append(_event(pr, "review", key, review["date"], review["user"], pr.url, verb, state=state))
    return sorted(events, key=lambda e: (e.published, e.id))


def ci_result(statuses: list[dict]) -> str:
    states = {s["state"] for s in statuses}
    if not states:
        return ""
    if states & {"FAILED", "STOPPED"}:
        return "failed"
    if "INPROGRESS" in states:
        return "pending"
    return "succeeded"


def ci_event(pr: Pr, statuses: list[dict], previous: str) -> tuple[str, PrEvent | None]:
    """Return the new CI state (`<sha>:<result>`) and an entry when the head reached a new final result."""
    result = ci_result(statuses)
    if not result:
        return "", None
    state = f"{pr.head_sha}:{result}"
    if result == "pending" or state == previous:
        return state, None
    latest = max(statuses, key=lambda s: s["updated_on"])
    failed = [s for s in statuses if s["state"] in ("FAILED", "STOPPED")]
    event = PrEvent(
        id=f"{ID_PREFIX}bitbucket/{pr.repo}/{pr.number}/ci/{pr.head_sha}/{result}/{iso(latest['updated_on'])}",
        repo=pr.repo,
        number=pr.number,
        pr_title=pr.title,
        pr_url=pr.url,
        type="ci",
        state=result,
        author="pipelines",
        author_name="CI",
        published=iso(latest["updated_on"]),
        url=(failed[0] if failed else latest)["url"],
        title=f"[{pr.label}] CI {result} on {pr.head_sha[:7]}",
        content="\n".join(f"{s.get('name') or s['key']}: {s['state']}" for s in statuses),
        sha=pr.head_sha,
    )
    return state, event


class BitbucketPrs:
    def __init__(self, bitbucket: Bitbucket, store: Store) -> None:
        self.bitbucket = bitbucket
        self.store = store
        store.create_tables(SCHEMA, dated=["bitbucket_pr_events"])

    def refresh_pr(self, repo: str, number: int) -> None:
        item = self.bitbucket.get(f"/repositories/{repo}/pullrequests/{number}", f"fields={','.join(ITEM_FIELDS)}")
        pr = pr_from_item(item)  # the repo as Bitbucket spells it
        found = self.store.select(
            PrRefresh, "SELECT * FROM bitbucket_prs WHERE repo=? AND number=?", (pr.repo, pr.number)
        )
        stored = found[0] if found else None
        events: list[PrEvent] = []
        known = stored.commits if stored else []
        refreshed_at = stored.refreshed_at if stored else ""
        if not stored or stored.fingerprint != pr.fingerprint:
            base = f"/repositories/{pr.repo}/pullrequests/{pr.number}"
            activity = self.bitbucket.get_all(f"{base}/activity", "pagelen=50")
            heads = {a["update"]["source"]["commit"]["hash"] for a in activity if "update" in a}
            commits = []
            if len(heads) > 1 and heads - set(known):  # pushes after the opening: list their commits
                commits = self.bitbucket.get(f"{base}/commits", "pagelen=100").get("values", [])
            events = activity_events(pr, item, activity, commits)
            known, refreshed_at = sorted(heads | set(known)), now_iso()
        ci_state = stored.ci_state if stored else ""
        if pr.state == "open":
            statuses = self.bitbucket.get_all(f"/repositories/{pr.repo}/commit/{pr.head_sha}/statuses", "pagelen=100")
            ci_state, ci = ci_event(pr, statuses, ci_state)
            events += [ci] if ci else []
        with self.store.transaction():
            self.store.insert("bitbucket_pr_events", events)
            self.store.save(
                "bitbucket_prs", PrRefresh(pr.repo, pr.number, pr.fingerprint, known, ci_state, refreshed_at)
            )

    def refresh_new_prs(self, repo: str) -> None:
        page = self.bitbucket.get(
            f"/repositories/{repo}/pullrequests",
            "pagelen=30",
            "sort=-created_on",
            "state=OPEN",
            "state=MERGED",
            "state=DECLINED",
            "state=SUPERSEDED",
            f"fields={LIST_FIELDS}",
        )
        self.store.insert("bitbucket_pr_events", new_pr_events(page.get("values", [])))

    def refresh_new_reviewers(self, repo: str) -> None:
        page = self.bitbucket.get(f"/repositories/{repo}/pullrequests/activity", "pagelen=50")
        self.store.insert("bitbucket_pr_events", repo_reviewer_events(page.get("values", [])))

    def _entries(self, where: str, params: tuple, limit: int) -> list[Entry]:
        events = self.store.select(
            PrEvent,
            f"SELECT * FROM bitbucket_pr_events WHERE {where} ORDER BY published DESC, id DESC LIMIT ?",
            (*params, limit),
        )
        return [e.entry() for e in events]

    def entries(self, repo: str, number: int, limit: int) -> list[Entry]:
        """Everything on one PR, newest first."""
        return self._entries("lower(repo)=lower(?) AND number=?", (repo, number), limit)

    def new_pr_entries(self, repo: str, limit: int) -> list[Entry]:
        """The opening of each PR in a repo, newest first."""
        return self._entries("lower(repo)=lower(?) AND type='pr' AND state='opened'", (repo,), limit)

    def new_reviewer_entries(self, repo: str, limit: int) -> list[Entry]:
        """Each reviewer added to any PR of a repo, newest first."""
        return self._entries("lower(repo)=lower(?) AND type='reviewer' AND state='added'", (repo,), limit)
