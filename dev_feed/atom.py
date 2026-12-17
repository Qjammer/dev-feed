"""Atom feeds: an `Entry` is what an Atom entry shows; whoever builds it decides its category terms and attributes."""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from dev_feed.config import settings

ATOM = "http://www.w3.org/2005/Atom"
DF = "urn:dev-feed:1"
# Entry ids are ID_PREFIX + "<host>/<repo>/<number>/<type>/<key>"; they never change once an entry is published.
ID_PREFIX = "tag:dev-feed,2026:"
EMPTY_UPDATED = "1970-01-01T00:00:00Z"
# Characters XML 1.0 can't carry (C0 controls other than tab, newline, carriage return).
INVALID_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

ET.register_namespace("", ATOM)
ET.register_namespace("df", DF)


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    published: str
    author_name: str
    # The event itself (a comment, a review, a commit comparison, a run, ...).
    url: str
    # What the feed follows (the PR, branch, run, issue or sprint).
    subject_title: str
    subject_url: str
    content: str
    # Category terms, which subscriptions filter on.
    terms: list[str]
    # The <df:event> attributes; empty values are left out.
    attributes: dict[str, str | int | None]


def _clean(text: object) -> str:
    return INVALID_XML.sub("", str(text))


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrs: object) -> ET.Element:
    element = ET.SubElement(parent, f"{{{ATOM}}}{tag}", {k: _clean(v) for k, v in attrs.items()})
    if text is not None:
        element.text = _clean(text)
    return element


def _entry(feed: ET.Element, entry: Entry) -> None:
    element = _sub(feed, "entry")
    _sub(element, "id", entry.id)
    _sub(element, "title", entry.title)
    _sub(element, "published", entry.published)
    _sub(element, "updated", entry.published)
    author = _sub(element, "author")
    _sub(author, "name", entry.author_name)
    _sub(element, "link", rel="alternate", href=entry.url)
    _sub(element, "link", rel="related", href=entry.subject_url, title=entry.subject_title)
    for term in entry.terms:
        _sub(element, "category", term=term)
    _sub(element, "content", entry.content[: settings.content_max_chars], type="text")
    attributes = {k: _clean(v) for k, v in entry.attributes.items() if v not in (None, "")}
    ET.SubElement(element, f"{{{DF}}}event", attributes)


def build_feed(feed_id: str, title: str, link: str | None, entries: list[Entry]) -> bytes:
    entries = sorted(entries, key=lambda e: (e.published, e.id), reverse=True)
    feed = ET.Element(f"{{{ATOM}}}feed")
    _sub(feed, "id", feed_id)
    _sub(feed, "title", title)
    _sub(feed, "updated", entries[0].published if entries else EMPTY_UPDATED)
    _sub(feed, "generator", "dev-feed")
    if link:
        _sub(feed, "link", rel="alternate", href=link)
    for entry in entries:
        _entry(feed, entry)
    ET.indent(feed)
    return ET.tostring(feed, encoding="utf-8", xml_declaration=True) + b"\n"
