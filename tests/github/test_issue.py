import tempfile
import unittest
from pathlib import Path

from dev_feed.cli import CliError
from dev_feed.github import issue as github_issue
from dev_feed.github.api import GitHub
from dev_feed.github.issue import GitHubIssues, Issue, IssueEvent, IssueRefresh
from dev_feed.store import Store
from tests.helpers import FakeCli, fixture

CLI = "cli/cli"
OPENCODE = "anomalyco/opencode"


def key(event: IssueEvent) -> str:
    return event.id.split(f"/{event.number}/{event.type}/", 1)[1]


def issue(repo: str, number: int, title: str = "") -> Issue:
    return Issue(repo, number, title, f"https://github.com/{repo}/issues/{number}")


class GitHubIssueEventsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.issue = github_issue.issue_from_api(fixture("github/issue_cli11272.json"))
        self.events = github_issue.timeline_events(self.issue, fixture("github/timeline_cli11272.json"))

    def of(self, type_: str, state: str | None = None) -> list[IssueEvent]:
        return [e for e in self.events if e.type == type_ and state in (None, e.state)]

    def test_issue_from_api(self) -> None:
        self.assertEqual(
            self.issue,
            Issue(CLI, 11272, "Include `isImmutable` in `release list`", "https://github.com/cli/cli/issues/11272"),
        )
        self.assertEqual(self.issue.label, "cli#11272")

    def test_opened_event_carries_the_description(self) -> None:
        event = github_issue.opened_event(fixture("github/issue_cli11272.json"))

        self.assertEqual((event.type, event.state, event.author), ("issue", "opened", "bdehamer"))
        self.assertEqual(event.id, "tag:dev-feed,2026:github/cli/cli/11272/issue/opened/11272")
        self.assertEqual(event.published, "2025-07-10T18:50:42Z")
        self.assertEqual(event.title, '[cli#11272] bdehamer opened "Include `isImmutable` in `release list`"')
        self.assertTrue(event.content.startswith("Update the list of available JSON fields"))
        self.assertEqual(event.url, "https://github.com/cli/cli/issues/11272")

    def test_the_kinds_of_a_timeline(self) -> None:
        # mentioned, subscribed and connected aren't entries
        self.assertEqual(
            [(e.type, e.state) for e in self.events],
            [
                ("label", "added"),
                ("reference", ""),
                ("label", "added"),
                ("comment", ""),
                ("label", "added"),
                ("label", "added"),
                ("comment", ""),
                ("reference", ""),
                ("comment", ""),
                ("label", "added"),
                ("comment", ""),
                ("issue", "closed"),
                ("label", "removed"),
                ("label", "removed"),
                ("issue", "reopened"),
                ("comment", ""),
                ("label", "removed"),
                ("reference", ""),
                ("assignee", "added"),
                ("issue", "closed"),
                ("comment", ""),
                ("comment", ""),
            ],
        )

    def test_comments(self) -> None:
        comment = self.of("comment")[0]

        self.assertEqual((comment.author, key(comment)), ("andyfeller", "3063669587"))
        self.assertEqual(comment.title, "[cli#11272] andyfeller commented")
        self.assertEqual(comment.url, "https://github.com/cli/cli/issues/11272#issuecomment-3063669587")
        self.assertTrue(comment.content)

    def test_labels_added_and_removed(self) -> None:
        added, removed = self.of("label", "added")[1], self.of("label", "removed")[0]

        self.assertEqual((added.author, added.label, key(added)), ("andyfeller", "gh-release", "added/18593336094"))
        self.assertEqual(added.title, "[cli#11272] andyfeller added the label gh-release")
        self.assertEqual(removed.title, "[cli#11272] babakks removed the label needs-user-input")
        self.assertIn("label:needs-user-input", removed.entry().terms)
        self.assertEqual(removed.entry().attributes["label"], "needs-user-input")

    def test_assignee_added(self) -> None:
        (assigned,) = self.of("assignee")

        self.assertEqual((assigned.state, assigned.author, assigned.assignee), ("added", "BagToad", "babakks"))
        self.assertEqual(key(assigned), "added/20644647399")
        self.assertEqual(assigned.title, "[cli#11272] BagToad assigned babakks")
        self.assertIn("assignee:babakks", assigned.entry().terms)

    def test_close_with_its_reason_and_reopen(self) -> None:
        not_planned, completed = self.of("issue", "closed")
        (reopened,) = self.of("issue", "reopened")

        self.assertEqual((not_planned.reason, not_planned.author), ("not_planned", "github-actions[bot]"))
        self.assertEqual(not_planned.title, "[cli#11272] github-actions[bot] closed it as not planned")
        self.assertEqual(key(not_planned), "closed/19625543937")
        self.assertEqual(
            [t for t in not_planned.entry().terms if t.split(":")[0] in ("type", "state", "reason")],
            ["type:issue", "state:closed", "reason:not_planned"],
        )
        self.assertEqual(not_planned.entry().attributes["reason"], "not_planned")
        # GitHub leaves out the reason of a close as completed
        self.assertEqual(
            (completed.reason, completed.title), ("completed", "[cli#11272] babakks closed it as completed")
        )
        self.assertEqual((reopened.title, reopened.reason), ("[cli#11272] babakks reopened it", ""))
        self.assertEqual(key(reopened), "reopened/19628552016")

    def test_a_duplicate(self) -> None:
        # cli/cli#14771's close, as its timeline gives it (the fields an entry reads)
        timeline = [
            {
                "event": "closed",
                "id": 33785911498,
                "actor": {"login": "BagToad"},
                "created_at": "2026-10-20T21:10:11Z",
                "state_reason": "duplicate",
            }
        ]

        (event,) = github_issue.timeline_events(issue(CLI, 14771), timeline)

        self.assertEqual(
            (event.state, event.reason, event.title),
            ("closed", "duplicate", "[cli#14771] BagToad closed it as duplicate"),
        )
        self.assertEqual(event.id, "tag:dev-feed,2026:github/cli/cli/14771/issue/closed/33785911498")

    def test_references_from_prs(self) -> None:
        first = self.of("reference")[0]

        self.assertEqual(key(first), "pr/3213149376")
        self.assertEqual(first.title, "[cli#11272] bdehamer referenced it in PR cli#11251")
        self.assertEqual(first.content, "Display immutable field in `release view` command")
        self.assertEqual(first.url, "https://github.com/cli/cli/pull/11251")
        self.assertIn("pr:https://github.com/cli/cli/pull/11251", first.entry().terms)

    def test_renames_and_assignees_removed(self) -> None:
        events = github_issue.timeline_events(issue(CLI, 11501), fixture("github/timeline_cli11501.json"))

        renamed = [e for e in events if (e.type, e.state) == ("issue", "renamed")]
        (unassigned,) = [e for e in events if (e.type, e.state) == ("assignee", "removed")]
        self.assertEqual(len(renamed), 2)
        self.assertEqual(
            renamed[1].title,
            '[cli#11501] jakub-g renamed it to "`gh pr create --reviewer ...` is slow in repos with many possible '
            'reviewers"',
        )
        self.assertEqual(
            renamed[1].content,
            '"`gh pr create --reviewer ...` from GitHub Actions is slow, takes one minute" → '
            '"`gh pr create --reviewer ...` is slow in repos with many possible reviewers"',
        )
        self.assertEqual((unassigned.author, unassigned.assignee), ("BagToad", "babakks"))
        self.assertEqual(unassigned.title, "[cli#11501] BagToad unassigned babakks")

    def test_references_from_commits_but_not_from_issues(self) -> None:
        events = github_issue.timeline_events(issue(OPENCODE, 701), fixture("github/timeline_opencode701.json"))

        references = [e for e in events if e.type == "reference"]
        self.assertEqual([e.pr.rsplit("/", 1)[-1] for e in references if e.pr], ["773"])  # not issue #8905
        commit = references[1]
        self.assertEqual(
            commit.url,
            "https://github.com/andreipromarketing-dev/opencode/commit/b61f54944439a2f5f50add2fd931fb2f578ad490",
        )
        self.assertEqual(commit.title, "[opencode#701] andreipromarketing-dev referenced it in commit opencode@b61f549")
        self.assertEqual(key(commit), "commit/24274620736")
        self.assertIn(f"commit:{commit.url}", commit.entry().terms)
        self.assertEqual(commit.entry().attributes["sha"], "b61f54944439a2f5f50add2fd931fb2f578ad490")
        self.assertEqual(len(references), 4)

    def test_terms_and_attributes(self) -> None:
        entry = self.of("label")[0].entry()

        self.assertEqual(
            entry.terms,
            [
                "host:github",
                "repo:https://github.com/cli/cli",
                "issue:https://github.com/cli/cli/issues/11272",
                "type:label",
                "state:added",
                "author:cliAutomation",
                "label:needs-triage",
            ],
        )
        self.assertEqual((entry.attributes["repo"], entry.attributes["issue"]), (CLI, 11272))
        self.assertEqual((entry.subject_title, entry.subject_url), (self.issue.title, self.issue.url))

    def test_new_issues_leave_out_prs(self) -> None:
        events = github_issue.new_issue_events(fixture("github/issues_new_opencode.json"))

        self.assertEqual([e.number for e in events], [67992, 67986, 67981, 67979, 67977])
        self.assertEqual({(e.type, e.state) for e in events}, {("issue", "opened")})
        self.assertEqual(events[0].id, "tag:dev-feed,2026:github/anomalyco/opencode/67992/issue/opened/67992")


class GitHubIssuesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")
        self.cli = FakeCli(
            {
                "/issues/11272/timeline": fixture("github/timeline_cli11272.json"),
                "/issues/11272": fixture("github/issue_cli11272.json"),
            }
        )
        self.issues = GitHubIssues(GitHub(self.cli), self.store)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def types(self) -> list[str]:
        return [str(e.attributes["type"]) for e in self.issues.entries(CLI, 11272, 100)]

    def test_first_request_reads_the_issue_and_its_timeline(self) -> None:
        self.issues.refresh_issue(CLI, 11272)

        self.assertEqual(
            self.cli.calls,
            [
                "gh api repos/cli/cli/issues/11272",
                "gh api --paginate repos/cli/cli/issues/11272/timeline?per_page=100&page=1",
            ],
        )
        self.assertEqual(len(self.types()), 23)
        self.assertEqual(self.types()[-1], "issue")
        self.assertEqual(self.store.select(IssueRefresh, "SELECT * FROM github_issues"), [IssueRefresh(CLI, 11272, 27)])

    def test_every_refresh_reads_from_the_page_of_the_last_item_seen(self) -> None:
        # References from PRs and commits don't move the issue's updated_at: every refresh reads the timeline.
        for seen, page in [(27, 1), (100, 1), (101, 2), (227, 3)]:
            self.store.save("github_issues", IssueRefresh(CLI, 11272, seen))
            self.cli.calls.clear()

            self.issues.refresh_issue(CLI, 11272)

            self.assertEqual(len(self.cli.calls), 2)
            self.assertTrue(self.cli.calls[1].endswith(f"&page={page}"), seen)

    def test_it_counts_the_items_seen(self) -> None:
        self.store.save("github_issues", IssueRefresh(CLI, 11272, 227))
        self.cli.answers = {"page=3": fixture("github/timeline_cli11272.json")[:10], **self.cli.answers}

        self.issues.refresh_issue(CLI, 11272)

        self.assertEqual(self.store.select(IssueRefresh, "SELECT * FROM github_issues")[0].seen, 210)

    def test_after_deletions_the_timeline_is_read_again(self) -> None:
        self.store.save("github_issues", IssueRefresh(CLI, 11272, 227))
        self.cli.answers = {"page=3": [], **self.cli.answers}

        self.issues.refresh_issue(CLI, 11272)

        self.assertEqual([c.rsplit("&", 1)[-1] for c in self.cli.calls[1:]], ["page=3", "page=1"])
        self.assertEqual(self.store.select(IssueRefresh, "SELECT * FROM github_issues")[0].seen, 27)

    def test_entries_are_stored_once(self) -> None:
        self.issues.refresh_issue(CLI, 11272)
        self.issues.refresh_issue(CLI, 11272)

        self.assertEqual(len(self.types()), 23)

    def test_a_pr_is_not_found(self) -> None:
        pull = next(i for i in fixture("github/issues_new_opencode.json") if "pull_request" in i)
        self.cli.answers = {"/issues/": pull}

        with self.assertRaises(CliError) as raised:
            self.issues.refresh_issue(OPENCODE, pull["number"])

        self.assertTrue(raised.exception.not_found)
        self.assertEqual(len(self.cli.calls), 1)
        self.assertEqual(self.issues.entries(OPENCODE, pull["number"], 100), [])

    def test_the_repo_is_stored_as_github_spells_it(self) -> None:
        self.issues.refresh_issue("CLI/Cli", 11272)

        self.assertEqual([r.repo for r in self.store.select(IssueRefresh, "SELECT * FROM github_issues")], [CLI])
        self.assertEqual(len(self.issues.entries("CLI/Cli", 11272, 100)), 23)

    def test_new_issues_are_only_openings(self) -> None:
        self.cli.answers["/issues?state=all"] = [fixture("github/issue_cli11272.json")]
        self.issues.refresh_issue(CLI, 11272)

        self.issues.refresh_new_issues(CLI)

        entries = self.issues.new_issue_entries(CLI, 100)
        self.assertEqual([(e.attributes["type"], e.attributes["state"]) for e in entries], [("issue", "opened")])

    def test_new_issues_cost_one_call(self) -> None:
        cli = FakeCli({"/issues?state=all": fixture("github/issues_new_opencode.json")})
        issues = GitHubIssues(GitHub(cli), self.store)

        issues.refresh_new_issues(OPENCODE)

        self.assertEqual(len(cli.calls), 1)
        self.assertEqual(len(issues.new_issue_entries(OPENCODE, 100)), 5)
        self.assertEqual(self.store.select(IssueRefresh, "SELECT * FROM github_issues"), [])
