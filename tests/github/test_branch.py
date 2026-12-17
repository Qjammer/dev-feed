import tempfile
import unittest
from pathlib import Path

from dev_feed.cli import CliError
from dev_feed.github import branch as github_branch
from dev_feed.github.api import GitHub
from dev_feed.github.branch import Commit, GitHubBranches
from dev_feed.store import Store
from tests.helpers import FakeCli, fixture

REPORTS = "Example-Org/reports"
FORCED_BRANCH = "ABC-9971_secondary-weekly-evaluation-activities"


def commits(name: str) -> list[Commit]:
    return [github_branch.commit(c) for c in fixture(f"github/{name}")["commits"]]


def branch_push(branch: str, activity: dict, added: list[Commit], removed: list[Commit]) -> github_branch.BranchPush:
    return github_branch.branch_push(REPORTS, branch, github_branch.push(REPORTS, branch, activity, added, removed))


class GitHubPushTest(unittest.TestCase):
    def test_a_merge_lists_the_commits_it_added(self) -> None:
        merge = fixture("github/activity_main.json")[0]

        pushed = branch_push("main", merge, commits("compare_main_merge.json"), [])

        self.assertEqual((pushed.state, pushed.author, pushed.published), ("merged", "bob", "2026-11-17T15:26:16Z"))
        self.assertEqual(pushed.title, "[reports@main] bob merged 4 commits")
        self.assertEqual(pushed.id, f"tag:dev-feed,2026:github/{REPORTS}/0/push/main/{merge['id']}")
        self.assertEqual(
            (pushed.sha, pushed.before, len(pushed.commits), pushed.removed), (merge["after"], merge["before"], 4, [])
        )
        lines = pushed.content.splitlines()
        self.assertEqual(lines[0], "Added:")
        commit = next(c for c in fixture("github/compare_main_merge.json")["commits"] if c["sha"].startswith("9ce960d"))
        self.assertEqual(
            lines[-1], f"+ 9ce960d {commit['commit']['message'].splitlines()[0]} ({commit['commit']['author']['name']})"
        )
        self.assertEqual(
            pushed.url, f"https://github.com/{REPORTS}/compare/{merge['before'][:12]}...{merge['after'][:12]}"
        )
        entry = pushed.entry()
        self.assertEqual(
            entry.terms,
            [
                "host:github",
                f"repo:https://github.com/{REPORTS}",
                f"branch:https://github.com/{REPORTS}/tree/main",
                "type:push",
                "state:merged",
                "author:bob",
            ],
        )
        self.assertEqual((entry.subject_title, entry.attributes["force"]), ("main", None))

    def test_a_force_push_lists_what_it_added_and_removed(self) -> None:
        force = fixture("github/activity_force_push.json")[0]

        pushed = branch_push(
            FORCED_BRANCH, force, commits("compare_force_added.json"), commits("compare_force_removed.json")
        )

        self.assertEqual(pushed.state, "forced")
        self.assertEqual(pushed.title, f"[reports@{FORCED_BRANCH}] bob force-pushed: 6 commits added, 5 removed")
        self.assertEqual((len(pushed.commits), len(pushed.removed)), (6, 5))
        self.assertEqual(pushed.entry().attributes["force"], "true")
        self.assertIn("Removed:", pushed.content)
        commit = next(
            c for c in fixture("github/compare_force_removed.json")["commits"] if c["sha"].startswith("7d6899d")
        )
        self.assertIn(f"- 7d6899d {commit['commit']['message'].splitlines()[0]}", pushed.content)

    def test_branch_creation_and_deletion(self) -> None:
        base = fixture("github/activity_main.json")[0]
        created = dict(base, activity_type="branch_creation", before="0" * 40)
        deleted = dict(base, activity_type="branch_deletion", after="0" * 40)

        self.assertEqual(branch_push("main", created, [], []).title, "[reports@main] bob created the branch")
        self.assertEqual(branch_push("main", deleted, [], []).state, "deleted")
        self.assertEqual(branch_push("main", deleted, [], []).url, f"https://github.com/{REPORTS}/tree/main")


class GitHubBranchesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state.sqlite3")

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def states(self, branches: GitHubBranches, branch: str) -> list[str]:
        return [str(e.attributes["state"]) for e in branches.entries(REPORTS, branch, 100)]

    def test_compares_each_new_push_once(self) -> None:
        cli = FakeCli(
            {
                "/activity?ref=refs/heads/main": fixture("github/activity_main.json"),
                "/compare/": fixture("github/compare_main_merge.json"),
            }
        )
        branches = GitHubBranches(GitHub(cli), self.store)

        branches.refresh_branch(REPORTS, "main")
        calls = len(cli.calls)
        branches.refresh_branch(REPORTS, "main")

        self.assertEqual(calls, 1 + 3)  # the activity, and one comparison per merge
        self.assertEqual(len(cli.calls), calls + 1)  # nothing new: only the activity
        self.assertEqual(self.states(branches, "main"), ["merged"] * 3)
        self.assertEqual(branches.entries(REPORTS, "other", 100), [])

    def test_only_pushes_newer_than_the_newest_stored_are_compared(self) -> None:
        activity = fixture("github/activity_main.json")
        answers = {
            "/activity?ref=refs/heads/main": activity[1:],
            "/compare/": fixture("github/compare_main_merge.json"),
        }
        cli = FakeCli(answers)
        branches = GitHubBranches(GitHub(cli), self.store)
        branches.refresh_branch(REPORTS, "main")
        cli.calls.clear()
        answers["/activity?ref=refs/heads/main"] = activity

        branches.refresh_branch(REPORTS, "main")

        self.assertEqual(len([c for c in cli.calls if "/compare/" in c]), 1)
        self.assertEqual(len(self.states(branches, "main")), 3)

    def test_pushes_older_than_the_newest_stored_are_not_looked_at(self) -> None:
        activity = fixture("github/activity_main.json")
        answers = {
            "/activity?ref=refs/heads/main": activity[:1],
            "/compare/": fixture("github/compare_main_merge.json"),
        }
        cli = FakeCli(answers)
        branches = GitHubBranches(GitHub(cli), self.store)
        branches.refresh_branch(REPORTS, "main")
        cli.calls.clear()
        answers["/activity?ref=refs/heads/main"] = activity

        branches.refresh_branch(REPORTS, "main")

        self.assertEqual(len(cli.calls), 1)  # only the activity
        self.assertEqual(len(self.states(branches, "main")), 1)

    def test_a_branch_without_activity_must_exist(self) -> None:
        cli = FakeCli(
            {"/activity?ref=refs/heads/gone": [], "/branches/gone": CliError(["gh"], "gh: Branch not found (HTTP 404)")}
        )

        with self.assertRaises(CliError) as caught:
            GitHubBranches(GitHub(cli), self.store).refresh_branch(REPORTS, "gone")

        self.assertTrue(caught.exception.not_found)

    def test_a_force_push_also_compares_backwards(self) -> None:
        cli = FakeCli(
            {
                "activity?ref=refs/heads/ABC-9971": fixture("github/activity_force_push.json"),
                "compare/af1329ff": fixture("github/compare_force_removed.json"),
                "compare/4aa1ae77": fixture("github/compare_force_added.json"),
            }
        )
        branches = GitHubBranches(GitHub(cli), self.store)

        branches.refresh_branch(REPORTS, FORCED_BRANCH)

        entry = branches.entries(REPORTS, FORCED_BRANCH, 100)[0]
        self.assertEqual(entry.attributes["state"], "forced")
        self.assertEqual(
            (len(str(entry.attributes["commits"]).split()), len(str(entry.attributes["removed"]).split())), (6, 5)
        )
