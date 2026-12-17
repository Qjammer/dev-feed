import tempfile
import unittest
from pathlib import Path

from dev_feed.bitbucket import branch as bitbucket_branch
from dev_feed.bitbucket.api import Bitbucket
from dev_feed.bitbucket.branch import BitbucketBranches
from dev_feed.store import Store
from tests.helpers import FakeCli, fixture

APOLLO = "example-team/app"


class BitbucketPushTest(unittest.TestCase):
    def test_a_move_seen_between_refreshes(self) -> None:
        added = [bitbucket_branch.commit(c) for c in fixture("bitbucket/commits_pushed.json")["values"]]

        pushed = bitbucket_branch.push(
            APOLLO, "master", "4d097725" + "0" * 32, "efcc9997" + "0" * 32, added, [], "2026-11-18T09:00:00Z"
        )

        self.assertEqual((pushed.state, pushed.published), ("pushed", "2026-11-18T09:00:00Z"))
        self.assertEqual(pushed.title, "[app@master] pushed 5 commits")
        self.assertEqual(pushed.id, f"tag:dev-feed,2026:bitbucket/{APOLLO}/0/push/master/4d0977250000..efcc99970000")
        first = fixture("bitbucket/commits_pushed.json")["values"][0]["message"].splitlines()[0]
        self.assertIn(f"+ efcc999 {first}", pushed.content)
        self.assertIn("Heidi Example", pushed.content)
        entry = pushed.entry()
        self.assertEqual(
            entry.terms,
            [
                "host:bitbucket",
                f"repo:https://bitbucket.org/{APOLLO}",
                f"branch:https://bitbucket.org/{APOLLO}/branch/master",
                "type:push",
                "state:pushed",
            ],
        )
        self.assertEqual(entry.url, f"https://bitbucket.org/{APOLLO}/commits/efcc9997" + "0" * 32)

    def test_commits_removed_make_it_a_force_push(self) -> None:
        commit = bitbucket_branch.commit(fixture("bitbucket/commits_pushed.json")["values"][1])

        pushed = bitbucket_branch.push(APOLLO, "feat/x", "a" * 40, "b" * 40, [], [commit], "2026-11-18T09:00:00Z")

        self.assertEqual(
            (pushed.state, pushed.title), ("forced", "[app@feat/x] force-pushed: 0 commits added, 1 removed")
        )
        self.assertEqual(pushed.entry().subject_url, f"https://bitbucket.org/{APOLLO}/branch/feat/x")


class BitbucketBranchesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_the_first_request_records_the_head_and_a_move_is_one_entry(self) -> None:
        head = fixture("bitbucket/branch_master.json")
        moved = {"name": "master", "target": dict(head["target"], hash="f" * 40)}
        answers = {"/refs/branches/master": head}
        cli = FakeCli(answers)
        branches = BitbucketBranches(Bitbucket(cli), self.store)

        branches.refresh_branch(APOLLO, "master")
        self.assertEqual(branches.entries(APOLLO, "master", 100), [])
        answers.update(
            {
                "/refs/branches/master": moved,
                "exclude=efcc9997": fixture("bitbucket/commits_pushed.json"),
                "exclude=ffff": fixture("bitbucket/commits_none_removed.json"),
            }
        )
        branches.refresh_branch(APOLLO, "master")
        branches.refresh_branch(APOLLO, "master")

        entries = branches.entries(APOLLO, "master", 100)
        self.assertEqual(
            [(e.attributes["state"], len(str(e.attributes["commits"]).split())) for e in entries], [("pushed", 5)]
        )
        self.assertEqual(len(cli.calls), 1 + 3 + 1)
