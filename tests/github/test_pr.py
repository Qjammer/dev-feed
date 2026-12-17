import tempfile
import unittest
from pathlib import Path

from dev_feed.github import pr as github_pr
from dev_feed.github.api import GitHub
from dev_feed.github.pr import GitHubPrs, PrEvent, PrRefresh
from dev_feed.store import Store
from tests.helpers import FakeCli, fixture

CM = "Example-Org/classroom"


def key(event: PrEvent) -> str:
    return event.id.split(f"/{event.number}/{event.type}/", 1)[1]


class GitHubPrTest(unittest.TestCase):
    def test_pr_from_search_item_reads_repo_number_and_merge_state(self) -> None:
        items = fixture("github/search.json")["items"]
        merged = next(i for i in items if i["pull_request"]["merged_at"])

        pr = github_pr.pr_from_search_item(merged)

        self.assertTrue(pr.repo.startswith("Example-Org/"))
        self.assertEqual(pr.number, merged["number"])
        self.assertEqual(pr.state, "merged")
        self.assertEqual(pr.updated_at, merged["updated_at"])

    def test_pr_from_pull_has_head_sha_and_label(self) -> None:
        pr = github_pr.pr_from_pull(fixture("github/pull_cm1187.json"))

        self.assertEqual(pr.repo, CM)
        self.assertEqual(pr.label, "classroom#1187")
        self.assertEqual(pr.state, "merged")
        self.assertEqual(pr.head_sha, "f72889be2f50842c44cb772c4fc4e9e03bac9fae")
        self.assertEqual(pr.author, "alice")


class GitHubEventsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pr = github_pr.pr_from_pull(fixture("github/pull_cm1187.json"))

    def test_opened_event_carries_the_description(self) -> None:
        event = github_pr.opened_event(self.pr, fixture("github/pull_cm1187.json"))

        self.assertEqual((event.type, event.state), ("pr", "opened"))
        self.assertEqual(event.id, f"tag:dev-feed,2026:github/{CM}/1187/pr/opened/1187")
        self.assertEqual(event.published, "2026-10-26T09:15:24Z")
        self.assertEqual(event.content, fixture("github/pull_cm1187.json")["body"])
        self.assertTrue(event.title.startswith("[classroom#1187] alice opened"))

    def test_timeline_yields_approvals_and_merge_but_not_the_simultaneous_close(self) -> None:
        events = [
            e
            for e in github_pr.timeline_events(self.pr, fixture("github/timeline_cm1187.json"))
            if e.type != "reviewer"
        ]

        summary = [(e.type, e.state, e.author, e.published) for e in events]
        self.assertEqual(
            summary,
            [
                ("review", "approved", "grace", "2026-10-27T10:57:21Z"),
                ("review", "approved", "bob", "2026-10-27T11:09:53Z"),
                ("pr", "merged", "alice", "2026-10-27T11:48:48Z"),
            ],
        )
        self.assertEqual(events[0].title, "[classroom#1187] grace approved")
        self.assertEqual(events[0].id, f"tag:dev-feed,2026:github/{CM}/1187/review/5665918116")
        self.assertEqual(events[2].id, f"tag:dev-feed,2026:github/{CM}/1187/pr/merged/34361578717")
        self.assertIn("pullrequestreview-5665918116", events[0].url)

    def test_close_a_second_after_the_merge_is_not_an_entry(self) -> None:
        # reports#24: merged at 12:07:35, closed at 12:07:36
        timeline = [
            {
                "event": "merged",
                "id": 34363077294,
                "actor": {"login": "alice"},
                "created_at": "2026-10-27T12:07:35Z",
            },
            {
                "event": "closed",
                "id": 34363077610,
                "actor": {"login": "alice"},
                "created_at": "2026-10-27T12:07:36Z",
            },
        ]

        self.assertEqual([e.state for e in github_pr.timeline_events(self.pr, timeline)], ["merged"])

    def test_timeline_comments_reviews_and_state_changes(self) -> None:
        events = github_pr.timeline_events(self.pr, fixture("github/timeline_handmade.json"))

        summary = [(e.type, e.state, key(e)) for e in events]
        self.assertEqual(
            summary,
            [
                ("comment", "", "3400000001"),
                ("review", "changes_requested", "5600000002"),
                ("pr", "closed", "closed/34000000001"),
                ("pr", "reopened", "reopened/34000000002"),
            ],
        )
        self.assertEqual(events[0].content, "Synthetic text 556")
        self.assertEqual(events[0].title, "[classroom#1187] grace commented")
        self.assertEqual(events[1].title, "[classroom#1187] bob requested changes")

    def test_review_comments_have_file_and_line(self) -> None:
        pr = github_pr.pr_from_pull(fixture("github/pull_cm1074.json"))

        events = github_pr.review_comment_events(pr, fixture("github/review_comments_cm1074.json"))

        self.assertEqual(len(events), 4)
        first, second = events[0], events[1]
        self.assertEqual(first.type, "inline_comment")
        self.assertEqual(key(first), "4258849371")
        self.assertEqual((first.path, first.line), ("app/src/example.ts", 6))
        self.assertEqual(
            first.title,
            "[classroom#1074] bob commented on example.ts:6",
        )
        self.assertEqual(second.line, 15)  # outdated comment: falls back to original_line
        self.assertEqual(first.content, "Synthetic comment")


class GitHubCiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pr = github_pr.pr_from_pull(fixture("github/pull_cm1187.json"))

    def test_all_green_is_succeeded(self) -> None:
        runs = fixture("github/check_runs_success.json")["check_runs"]

        ci_state, event = github_pr.ci_event(self.pr, runs, "")
        assert event is not None

        self.assertEqual(ci_state, f"{self.pr.head_sha}:succeeded")
        self.assertEqual(event.type, "ci")
        self.assertEqual(event.state, "succeeded")
        self.assertEqual(key(event), f"{self.pr.head_sha}/succeeded/121585654728")
        self.assertEqual(event.title, "[classroom#1187] CI succeeded on f72889b")
        self.assertEqual(event.published, "2026-10-26T13:00:49Z")
        self.assertEqual(event.author, "github-actions")

    def test_a_failed_job_fails_and_is_named(self) -> None:
        runs = fixture("github/check_runs_failure.json")["check_runs"]

        _, event = github_pr.ci_event(self.pr, runs, "")
        assert event is not None

        self.assertEqual(event.state, "failed")
        self.assertIn("typecheck: failure", event.content)
        self.assertIn("/job/", event.url)

    def test_same_result_as_last_poll_emits_nothing(self) -> None:
        runs = fixture("github/check_runs_success.json")["check_runs"]

        ci_state, event = github_pr.ci_event(self.pr, runs, f"{self.pr.head_sha}:succeeded")

        self.assertEqual(ci_state, f"{self.pr.head_sha}:succeeded")
        self.assertIsNone(event)

    def test_running_checks_are_pending_without_entry(self) -> None:
        runs = fixture("github/check_runs_success.json")["check_runs"]
        runs[0] = dict(runs[0], status="in_progress", conclusion=None)

        ci_state, event = github_pr.ci_event(self.pr, runs, f"{self.pr.head_sha}:failed")

        self.assertEqual(ci_state, f"{self.pr.head_sha}:pending")
        self.assertIsNone(event)

    def test_no_checks_means_no_ci(self) -> None:
        self.assertEqual(github_pr.ci_event(self.pr, [], ""), ("", None))


class GitHubReviewerTest(unittest.TestCase):
    def test_review_requests_in_the_pr_timeline(self) -> None:
        pr = github_pr.pr_from_pull(fixture("github/pull_cm1187.json"))

        events = [
            e for e in github_pr.timeline_events(pr, fixture("github/timeline_cm1187.json")) if e.type == "reviewer"
        ]

        self.assertEqual(len(events), 5)
        first = events[0]
        self.assertEqual(
            (first.state, first.author, first.reviewer),
            ("added", "alice", "carol"),
        )
        self.assertEqual(first.title, "[classroom#1187] alice requested a review from carol")
        self.assertEqual(key(first), "added/34242121884")
        self.assertIn("reviewer:carol", first.entry().terms)

    def test_removed_and_team_requests(self) -> None:
        pr = github_pr.pr_from_pull(fixture("github/pull_cm1187.json"))
        actor = {"login": "bob"}
        timeline = [
            {
                "event": "review_request_removed",
                "id": 1,
                "actor": actor,
                "requested_reviewer": {"login": "grace"},
                "created_at": "2026-11-16T10:00:00Z",
            },
            {
                "event": "review_requested",
                "id": 2,
                "actor": actor,
                "requested_team": {"slug": "backend"},
                "created_at": "2026-11-16T10:01:00Z",
            },
        ]

        removed, team = github_pr.timeline_events(pr, timeline)

        self.assertEqual((removed.state, removed.reviewer), ("removed", "grace"))
        self.assertEqual(removed.title, "[classroom#1187] bob removed grace from the reviewers")
        self.assertEqual(team.reviewer, "Example-Org/backend")

    def test_repo_review_requests_have_the_same_ids_as_the_pr_timeline(self) -> None:
        events = github_pr.repo_reviewer_events(fixture("github/issue_events_api_reports.json"))

        self.assertEqual(
            [(e.number, e.state, e.reviewer) for e in events],
            [
                (72, "added", "grace"),
                (72, "added", "alice"),
                (71, "added", "alice"),
            ],
        )
        self.assertEqual(events[1].id, "tag:dev-feed,2026:github/Example-Org/reports/72/reviewer/added/36302338305")
        self.assertEqual(events[1].author, "bob")
        self.assertEqual(events[1].pr_url, "https://github.com/Example-Org/reports/pull/72")

    def test_new_prs_are_their_openings(self) -> None:
        events = github_pr.new_pr_events(fixture("github/pulls_new_api_reports.json"))

        self.assertEqual(
            [(e.number, e.type, e.state, e.author) for e in events],
            [
                (72, "pr", "opened", "bob"),
                (71, "pr", "opened", "grace"),
                (69, "pr", "opened", "bob"),
                (68, "pr", "opened", "bob"),
            ],
        )
        self.assertEqual(events[0].id, "tag:dev-feed,2026:github/Example-Org/reports/72/pr/opened/72")


class SourceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def prs(self, cli: FakeCli | None = None) -> GitHubPrs:
        return GitHubPrs(GitHub(cli or FakeCli({})), self.store)

    def types(self, repo: str, number: int) -> list[tuple[str, str]]:
        return [(str(e.attributes["type"]), str(e.attributes["state"])) for e in self.prs().entries(repo, number, 100)]

    def pushes(self) -> list:
        return [e for e in self.prs().entries(CM, 1187, 100) if e.attributes["type"] == "push"]


class GitHubPrsTest(SourceTestCase):
    def answers(self, pull: dict, activity: list[dict] | None = None) -> dict:
        return {
            "/pulls/1187/comments": [],
            "/issues/1187/timeline": fixture("github/timeline_cm1187.json"),
            "/activity?ref=refs/heads/": fixture("github/activity_force_push.json") if activity is None else activity,
            "/compare/af1329ff": fixture("github/compare_force_removed.json"),
            "/compare/4aa1ae77": fixture("github/compare_force_added.json"),
            "/check-runs": fixture("github/check_runs_success.json"),
            "/pulls/1187": pull,
        }

    def test_first_request_reads_the_whole_pr(self) -> None:
        cli = FakeCli(self.answers(fixture("github/pull_cm1187.json")))

        GitHubPrs(GitHub(cli), self.store).refresh_pr(CM, 1187)

        kinds = [
            "pulls/1187 ",
            "timeline",
            "comments",
            f"activity?ref=refs/heads/{fixture('github/pull_cm1187.json')['head']['ref']}",
            "compare/4aa1ae77",
            "compare/af1329ff",
        ]
        self.assertEqual([next(k for k in kinds if k in c + " ") for c in cli.calls], kinds)
        self.assertEqual(
            [t for t in self.types(CM, 1187) if t[0] != "reviewer"],
            [("push", "forced"), ("pr", "merged"), ("review", "approved"), ("review", "approved"), ("pr", "opened")],
        )
        self.assertEqual(self.types(CM, 1187).count(("reviewer", "added")), 5)

    def test_pushes_to_the_source_branch_are_entries(self) -> None:
        cli = FakeCli(self.answers(fixture("github/pull_cm1187.json")))

        GitHubPrs(GitHub(cli), self.store).refresh_pr(CM, 1187)

        push = self.pushes()[0]
        attributes = push.attributes
        self.assertEqual((attributes["state"], attributes["author"], attributes["force"]), ("forced", "bob", "true"))
        self.assertEqual((len(str(attributes["commits"]).split()), len(str(attributes["removed"]).split())), (6, 5))
        self.assertIn(f"pr:https://github.com/{CM}/pull/1187", push.terms)  # a PR entry: its terms are pr:, not branch:
        self.assertFalse([t for t in push.terms if t.startswith("branch:")])
        self.assertEqual(push.title, "[classroom#1187] bob force-pushed: 6 commits added, 5 removed")

    def test_pushes_before_the_previous_refresh_were_already_seen(self) -> None:
        pull = fixture("github/pull_cm1187.json")
        cli = FakeCli(self.answers(pull, activity=[]))
        source = GitHubPrs(GitHub(cli), self.store)
        source.refresh_pr(CM, 1187)  # refreshed now; the recorded push is from 2026-11-17
        cli.answers.update(self.answers(dict(pull, updated_at="2099-01-01T00:00:00Z")))
        cli.calls.clear()

        source.refresh_pr(CM, 1187)

        self.assertFalse([c for c in cli.calls if "/compare/" in c])
        self.assertEqual(self.pushes(), [])

    def test_unchanged_pr_costs_one_call(self) -> None:
        cli = FakeCli(self.answers(fixture("github/pull_cm1187.json")))
        source = GitHubPrs(GitHub(cli), self.store)
        source.refresh_pr(CM, 1187)
        cli.calls.clear()

        source.refresh_pr(CM, 1187)

        self.assertEqual(len(cli.calls), 1)

    def test_open_pr_checks_ci_on_every_refresh(self) -> None:
        pull = dict(fixture("github/pull_cm1187.json"), state="open", merged_at=None, merged=False)
        cli = FakeCli(self.answers(pull))
        source = GitHubPrs(GitHub(cli), self.store)

        source.refresh_pr(CM, 1187)
        cli.calls.clear()
        source.refresh_pr(CM, 1187)

        self.assertEqual([c.rsplit("/", 1)[-1].split("?")[0] for c in cli.calls], ["1187", "check-runs"])
        self.assertIn(("ci", "succeeded"), self.types(CM, 1187))
        self.assertEqual(self.types(CM, 1187).count(("ci", "succeeded")), 1)

    def test_the_repo_is_stored_as_github_spells_it(self) -> None:
        cli = FakeCli(self.answers(fixture("github/pull_cm1187.json")))

        GitHubPrs(GitHub(cli), self.store).refresh_pr(CM.lower(), 1187)

        stored = self.store.select(PrRefresh, "SELECT * FROM github_prs")
        self.assertEqual([(r.repo, r.number) for r in stored], [(CM, 1187)])
        self.assertEqual(len(self.prs().entries(CM.lower(), 1187, 100)), len(self.types(CM, 1187)))


class GitHubDiscoveryTest(SourceTestCase):
    def test_github_new_prs_and_review_requests_cost_one_call_each(self) -> None:
        cli = FakeCli(
            {
                "/pulls?state=all": fixture("github/pulls_new_api_reports.json"),
                "/issues/events": fixture("github/issue_events_api_reports.json"),
            }
        )
        source = self.prs(cli)

        source.refresh_new_prs("Example-Org/reports")
        source.refresh_new_reviewers("Example-Org/reports")

        self.assertEqual(len(cli.calls), 2)
        self.assertEqual(len(source.new_pr_entries("Example-Org/reports", 100)), 4)
        self.assertEqual(len(source.new_reviewer_entries("Example-Org/reports", 100)), 3)
        self.assertEqual(self.store.select(PrRefresh, "SELECT * FROM github_prs"), [])  # their feeds aren't refreshed
