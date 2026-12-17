import unittest
import xml.etree.ElementTree as ET
from dataclasses import replace

from dev_feed import atom
from dev_feed.bitbucket import pr as bitbucket_pr
from dev_feed.config import settings
from dev_feed.github import pr as github_pr
from tests.helpers import NS, child, fixture


def pr_entries() -> list[atom.Entry]:
    pr = github_pr.pr_from_pull(fixture("github/pull_cm1187.json"))
    timeline = github_pr.timeline_events(pr, fixture("github/timeline_cm1187.json"))
    item = fixture("bitbucket/pr_list_apollo818.json")["values"][0]
    bb = bitbucket_pr.pr_from_item(item)
    activity = bitbucket_pr.activity_events(
        bb,
        item,
        fixture("bitbucket/activity_apollo818.json")["values"],
        fixture("bitbucket/commits_apollo818.json")["values"],
    )
    return [e.entry() for e in [*timeline, *activity] if e.type != "reviewer"]


class BuildFeedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = pr_entries()

    def test_feed_is_valid_atom_newest_first(self) -> None:
        root = ET.fromstring(
            atom.build_feed(
                "tag:dev-feed,2026:feed/all",
                "Activity",
                None,
                list(reversed(self.entries)),
            )
        )

        self.assertEqual(root.tag, "{http://www.w3.org/2005/Atom}feed")
        published = [e.findtext("a:published", "", NS) for e in root.findall("a:entry", NS)]
        self.assertEqual(published, sorted(published, reverse=True))
        self.assertEqual(root.findtext("a:updated", namespaces=NS), published[0])
        self.assertEqual(len(published), len(self.entries))

    def test_entry_fields_and_part_two_metadata(self) -> None:
        root = ET.fromstring(atom.build_feed("tag:dev-feed,2026:feed/all", "Activity", None, self.entries))
        entry = next(e for e in root.findall("a:entry", NS) if "grace" in e.findtext("a:title", "", NS))

        self.assertEqual(
            entry.findtext("a:id", namespaces=NS),
            "tag:dev-feed,2026:github/Example-Org/classroom/1187/review/5665918116",
        )
        self.assertEqual(entry.findtext("a:title", namespaces=NS), "[classroom#1187] grace approved")
        self.assertEqual(entry.findtext("a:author/a:name", namespaces=NS), "grace")
        self.assertIn("pullrequestreview-5665918116", child(entry, "a:link[@rel='alternate']").attrib["href"])
        terms = {c.attrib["term"] for c in entry.findall("a:category", NS)}
        self.assertEqual(
            terms,
            {
                "host:github",
                "repo:https://github.com/Example-Org/classroom",
                "pr:https://github.com/Example-Org/classroom/pull/1187",
                "type:review",
                "state:approved",
                "author:grace",
            },
        )
        meta = child(entry, "df:event")
        self.assertEqual(
            {k: meta.get(k) for k in ("host", "repo", "pr", "type", "state", "author")},
            {
                "host": "github",
                "repo": "Example-Org/classroom",
                "pr": "1187",
                "type": "review",
                "state": "approved",
                "author": "grace",
            },
        )
        related = child(entry, "a:link[@rel='related']").attrib
        self.assertEqual(related["href"], "https://github.com/Example-Org/classroom/pull/1187")

    def test_the_same_entries_give_the_same_bytes(self) -> None:
        first = atom.build_feed("tag:x", "t", None, self.entries)

        self.assertEqual(first, atom.build_feed("tag:x", "t", None, list(reversed(self.entries))))

    def test_control_characters_are_dropped(self) -> None:
        entry = replace(self.entries[0], content="colour \x1b[31mred\x1b[0m")

        root = ET.fromstring(atom.build_feed("tag:x", "t", None, [entry]))

        self.assertEqual(root.findtext("a:entry/a:content", namespaces=NS), "colour [31mred[0m")

    def test_empty_feed_is_valid(self) -> None:
        root = ET.fromstring(atom.build_feed("tag:x", "t", None, []))

        self.assertEqual(root.findall("a:entry", NS), [])
        self.assertTrue(root.findtext("a:updated", namespaces=NS))

    def test_long_content_is_cut(self) -> None:
        entry = replace(self.entries[0], content="x" * (settings.content_max_chars + 10))

        root = ET.fromstring(atom.build_feed("tag:x", "t", None, [entry]))

        self.assertEqual(len(root.findtext("a:entry/a:content", "", NS)), settings.content_max_chars)
