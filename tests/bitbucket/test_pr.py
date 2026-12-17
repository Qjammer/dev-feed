import tempfile
import unittest
from pathlib import Path

from dev_feed.bitbucket import pr as bitbucket_pr
from dev_feed.bitbucket.api import Bitbucket
from dev_feed.bitbucket.pr import BitbucketPrs, PrEvent
from dev_feed.store import Store
from tests.helpers import FakeCli, fixture

ME = "{d081eec8-2c51-4d24-b70d-cd6dce4c7e7a}"
PAU = "{c33e643b-a987-4cfc-9f19-83a794947c73}"
CLARA = "{4717e213-c1d8-44c4-aa03-c39687000e0e}"


def key(event: PrEvent) -> str:
    return event.id.split(f"/{event.number}/{event.type}/", 1)[1]


def item(name: str) -> dict:
    return fixture(f"bitbucket/{name}")["values"][0]


def activity(name: str) -> list[dict]:
    return fixture(f"bitbucket/{name}")["values"]


class BitbucketPrTest(unittest.TestCase):
    def test_pr_from_item(self) -> None:
        pr = bitbucket_pr.pr_from_item(item("pr_list_apollo818.json"))

        self.assertEqual(pr.repo, "example-team/app")
        self.assertEqual(pr.label, "app#818")
        self.assertEqual(pr.state, "merged")
        self.assertEqual(pr.head_sha, "d1778cad8c5e")
        self.assertEqual(pr.author, ME)

    def test_fingerprint_changes_with_an_approval(self) -> None:
        before = item("pr_list_apollo818.json")
        after = item("pr_list_apollo818.json")
        after["participants"][0]["approved"] = True

        self.assertNotEqual(bitbucket_pr.pr_from_item(before).fingerprint, bitbucket_pr.pr_from_item(after).fingerprint)
        self.assertEqual(
            bitbucket_pr.pr_from_item(before).fingerprint,
            bitbucket_pr.pr_from_item(item("pr_list_apollo818.json")).fingerprint,
        )


class BitbucketEventsTest(unittest.TestCase):
    def test_merged_pr_without_reviews(self) -> None:
        pr_item = item("pr_list_apollo818.json")
        pr = bitbucket_pr.pr_from_item(pr_item)

        events = bitbucket_pr.activity_events(
            pr, pr_item, activity("activity_apollo818.json"), fixture("bitbucket/commits_apollo818.json")["values"]
        )

        summary = [(e.type, e.state, e.published) for e in events if e.type != "reviewer"]
        self.assertEqual(summary, [("pr", "opened", "2026-10-26T10:28:00Z"), ("pr", "merged", "2026-10-26T13:02:33Z")])
        merged = next(e for e in events if e.state == "merged")
        self.assertEqual(merged.title, "[app#818] Alice Example merged")
        self.assertEqual(merged.id, "tag:dev-feed,2026:bitbucket/example-team/app/818/pr/merged/2026-10-26T13:02:33Z")
        self.assertEqual(merged.author, ME)
        self.assertEqual(events[0].content, pr_item["description"])

    def test_approvals(self) -> None:
        pr_item = item("pr_list_learning699.json")
        pr = bitbucket_pr.pr_from_item(pr_item)

        events = bitbucket_pr.activity_events(pr, pr_item, activity("activity_learning699.json"), [])

        reviews = [e for e in events if e.type == "review"]
        self.assertEqual(
            [(e.author_name, e.state, e.published) for e in reviews],
            [
                ("Grace Example", "approved", "2026-10-21T10:05:30Z"),
                ("Bob Example", "approved", "2026-10-21T11:05:17Z"),
            ],
        )
        self.assertEqual(reviews[0].title, "[learning#699] Grace Example approved")
        self.assertEqual(key(reviews[0]), "4717e213-c1d8-44c4-aa03-c39687000e0e/2026-10-21T10:05:30Z")
        self.assertEqual(reviews[0].url, pr.url)

    def test_one_push_per_new_head_with_its_commits_after_the_opening(self) -> None:
        pr_item = dict(item("pr_list_apollo818.json"), id=1585)
        pr = bitbucket_pr.pr_from_item(pr_item)

        events = bitbucket_pr.activity_events(
            pr,
            pr_item,
            activity("activity_platform1585.json"),
            fixture("bitbucket/commits_platform1585.json")["values"],
        )

        pushes = [e for e in events if e.type == "push"]
        self.assertEqual(
            [(key(e)[:12], e.published, len(e.commits)) for e in pushes],
            [
                ("e1f4dc898f3e", "2026-10-26T10:52:34Z", 1),
                ("a9ee3f466def", "2026-10-26T17:18:57Z", 1),
                ("f6f3e7fe73b5", "2026-10-27T08:40:23Z", 1),
            ],
        )
        self.assertEqual(pushes[0].title, "[app#1585] Bob Example pushed 1 commit")
        self.assertIn("e1f4dc8 Synthetic text 315", pushes[0].content)

    def test_comments_and_inline_comments(self) -> None:
        pr_item = dict(item("pr_list_apollo818.json"), id=1585)
        pr = bitbucket_pr.pr_from_item(pr_item)
        values = activity("activity_platform1585.json")
        inline = {
            "comment": dict(values[1]["comment"], id=1, inline={"path": "src/example.php", "from": None, "to": 42})
        }

        events = bitbucket_pr.activity_events(pr, pr_item, [*values, inline], [])

        comments = [e for e in events if e.type in ("comment", "inline_comment")]
        self.assertEqual(
            [(e.type, key(e), e.author) for e in comments],
            [
                ("comment", "887121604", ME),
                ("inline_comment", "1", ME),  # same time as the comment it copies, sorted by id
                ("comment", "888817896", PAU),
            ],
        )
        self.assertEqual(comments[1].title, "[app#1585] Alice Example commented on example.php:42")
        self.assertEqual((comments[1].path, comments[1].line), ("src/example.php", 42))
        self.assertEqual(comments[2].content, "Synthetic text 341")
        self.assertIn("#comment-888817896", comments[2].url)

    def test_declined_and_changes_requested(self) -> None:
        pr_item = dict(item("pr_list_apollo818.json"), state="DECLINED")
        pr = bitbucket_pr.pr_from_item(pr_item)
        values = activity("activity_apollo818.json")
        values[0]["update"] = dict(values[0]["update"], state="DECLINED")
        request = {
            "changes_request": {
                "date": "2026-10-26T11:00:00+00:00",
                "user": {"uuid": CLARA, "display_name": "Grace Example"},
            }
        }

        events = bitbucket_pr.activity_events(pr, pr_item, [*values, request], [])

        self.assertEqual(pr.state, "closed")
        closed = next(e for e in events if e.type == "pr" and e.state != "opened")
        self.assertEqual((closed.state, closed.title), ("closed", "[app#818] Alice Example declined"))
        review = next(e for e in events if e.type == "review")
        self.assertEqual(
            (review.state, review.title), ("changes_requested", "[app#818] Grace Example requested changes")
        )

    def test_deleted_comments_are_skipped(self) -> None:
        pr_item = item("pr_list_apollo818.json")
        values = activity("activity_platform1585.json")
        values[1]["comment"] = dict(values[1]["comment"], deleted=True)

        events = bitbucket_pr.activity_events(bitbucket_pr.pr_from_item(pr_item), pr_item, values, [])

        self.assertNotIn("887121604", [key(e) for e in events])


class BitbucketCiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.statuses = fixture("bitbucket/statuses_platform1594.json")["values"]
        self.pr = bitbucket_pr.pr_from_item(
            dict(item("pr_list_apollo818.json"), source={"commit": {"hash": "b4b196f7a499"}})
        )

    def test_successful_pipeline(self) -> None:
        ci_state, event = bitbucket_pr.ci_event(self.pr, self.statuses, "")
        assert event is not None

        self.assertEqual(ci_state, "b4b196f7a499:succeeded")
        self.assertEqual(event.title, "[app#818] CI succeeded on b4b196f")
        self.assertEqual(key(event), "b4b196f7a499/succeeded/2026-10-27T12:44:07Z")
        self.assertEqual(event.author, "pipelines")
        self.assertEqual(event.url, "https://bitbucket.org/example-team/example-platform/pipelines/results/7647")

    def test_failed_pipeline(self) -> None:
        statuses = [dict(self.statuses[0], state="FAILED")]

        ci_state, event = bitbucket_pr.ci_event(self.pr, statuses, "b4b196f7a499:pending")
        assert event is not None

        self.assertEqual((ci_state, event.state), ("b4b196f7a499:failed", "failed"))
        self.assertIn("Synthetic text 319: FAILED", event.content)

    def test_in_progress_and_repeated_results_emit_nothing(self) -> None:
        running = [dict(self.statuses[0], state="INPROGRESS")]

        self.assertEqual(bitbucket_pr.ci_event(self.pr, running, ""), ("b4b196f7a499:pending", None))
        self.assertEqual(
            bitbucket_pr.ci_event(self.pr, self.statuses, "b4b196f7a499:succeeded"), ("b4b196f7a499:succeeded", None)
        )
        self.assertEqual(bitbucket_pr.ci_event(self.pr, [], ""), ("", None))


class BitbucketReviewerTest(unittest.TestCase):
    def test_reviewers_added_in_the_pr_activity(self) -> None:
        pr_item = item("pr_list_apollo818.json")
        pr = bitbucket_pr.pr_from_item(pr_item)

        events = [
            e
            for e in bitbucket_pr.activity_events(pr, pr_item, activity("activity_apollo818.json"), [])
            if e.type == "reviewer"
        ]

        self.assertEqual(sorted((e.state, e.reviewer) for e in events), [("added", CLARA), ("added", PAU)])
        pau = next(e for e in events if e.reviewer == PAU)
        self.assertEqual(pau.title, "[app#818] Bob Example added as a reviewer")
        self.assertEqual(key(pau), "added/c33e643b-a987-4cfc-9f19-83a794947c73/2026-10-26T10:28:02Z")
        self.assertEqual(pau.author, ME)  # the PR's author: Bitbucket doesn't say who changed the reviewers

    def test_repo_activity_gives_review_requests_and_removals(self) -> None:
        events = bitbucket_pr.repo_reviewer_events(fixture("bitbucket/repo_activity_apollo.json")["values"])

        self.assertEqual(
            [(e.number, e.state, e.title) for e in events],
            [
                (833, "added", "[app#833] Dave Example added as a reviewer"),
                (833, "added", "[app#833] Carol Example added as a reviewer"),
                (833, "removed", "[app#833] Grace Example removed from the reviewers"),
                (833, "removed", "[app#833] Alice Example removed from the reviewers"),
            ],
        )
        self.assertEqual(events[0].pr_url, "https://bitbucket.org/example-team/app/pull-requests/833")

    def test_new_prs_are_their_openings(self) -> None:
        events = bitbucket_pr.new_pr_events(fixture("bitbucket/pr_new_apollo.json")["values"])

        self.assertEqual([(e.number, e.state) for e in events], [(833, "opened"), (832, "opened"), (831, "opened")])
        self.assertTrue(events[0].content)
        self.assertEqual(events[0].id, "tag:dev-feed,2026:bitbucket/example-team/app/833/pr/opened/833")


class SourceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def prs(self, cli: FakeCli | None = None) -> BitbucketPrs:
        return BitbucketPrs(Bitbucket(cli or FakeCli({})), self.store)

    def types(self, repo: str, number: int) -> list[tuple[str, str]]:
        return [(str(e.attributes["type"]), str(e.attributes["state"])) for e in self.prs().entries(repo, number, 100)]


class BitbucketPrsTest(SourceTestCase):
    REPO = "example-team/app"

    def answers(self, item: dict, statuses: dict | None = None) -> dict:
        return {
            "/818/activity": fixture("bitbucket/activity_apollo818.json"),
            "/818/commits": fixture("bitbucket/commits_apollo818.json"),
            "/statuses": statuses or {"values": []},
            "/pullrequests/818": item,
        }

    def test_first_request_reads_the_whole_pr(self) -> None:
        cli = FakeCli(self.answers(fixture("bitbucket/pr_list_apollo818.json")["values"][0]))

        BitbucketPrs(Bitbucket(cli), self.store).refresh_pr(self.REPO, 818)

        self.assertEqual(
            [c.split()[2] for c in cli.calls],
            [
                f"/repositories/{self.REPO}/pullrequests/818",
                f"/repositories/{self.REPO}/pullrequests/818/activity",
            ],
        )
        self.assertEqual(
            [t for t in self.types(self.REPO, 818) if t[0] != "reviewer"], [("pr", "merged"), ("pr", "opened")]
        )
        self.assertEqual(self.types(self.REPO, 818).count(("reviewer", "added")), 2)

    def test_pushes_after_the_opening_list_their_commits(self) -> None:
        item = dict(fixture("bitbucket/pr_list_apollo818.json")["values"][0], id=1585)
        cli = FakeCli(
            {
                "/1585/activity": fixture("bitbucket/activity_platform1585.json"),
                "/1585/commits": fixture("bitbucket/commits_platform1585.json"),
                "/pullrequests/1585": item,
            }
        )

        BitbucketPrs(Bitbucket(cli), self.store).refresh_pr(self.REPO, 1585)

        pushes = [e for e in self.prs().entries(self.REPO, 1585, 100) if e.attributes["type"] == "push"]
        self.assertEqual(len(pushes), 3)
        self.assertTrue(all(e.title.endswith("pushed 1 commit") for e in pushes))

    def test_unchanged_open_pr_costs_two_calls(self) -> None:
        item = dict(fixture("bitbucket/pr_list_apollo818.json")["values"][0], state="OPEN")
        statuses = fixture("bitbucket/statuses_platform1594.json")
        cli = FakeCli(self.answers(item, statuses))
        source = BitbucketPrs(Bitbucket(cli), self.store)
        source.refresh_pr(self.REPO, 818)
        cli.calls.clear()

        source.refresh_pr(self.REPO, 818)

        self.assertEqual([c.split()[2].rsplit("/", 1)[-1] for c in cli.calls], ["818", "statuses"])
        self.assertIn(("ci", "succeeded"), self.types(self.REPO, 818))


class BitbucketDiscoveryTest(SourceTestCase):
    def test_bitbucket_new_prs_and_reviewer_changes_cost_one_call_each(self) -> None:
        cli = FakeCli(
            {
                "/pullrequests/activity": fixture("bitbucket/repo_activity_apollo.json"),
                "/pullrequests": fixture("bitbucket/pr_new_apollo.json"),
            }
        )
        source = self.prs(cli)

        source.refresh_new_prs("example-team/app")
        source.refresh_new_reviewers("example-team/app")

        self.assertEqual(len(cli.calls), 2)
        self.assertEqual(len(source.new_pr_entries("example-team/app", 100)), 3)
        self.assertEqual(len(source.new_reviewer_entries("example-team/app", 100)), 2)
