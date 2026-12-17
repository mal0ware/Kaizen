"""World feed: where items come from (ADR 0011).

A :class:`FeedSource` returns :class:`FeedItem` rows. Two sources exist:

- :class:`FileFeedSource` reads RSS 2.0 or Atom XML from disk: one file, or
  every ``.xml``/``.rss``/``.atom`` file in a folder. This is the only source
  that does anything today. It never touches the network.
- :class:`HttpFeedSource` is the shape a real fetcher will take. It refuses to
  be built unless ``KAIZEN_WORLD_ALLOW_NETWORK=1`` is set, and even then its
  ``fetch`` raises: no HTTP fetcher is written yet.

Feed text is untrusted (see ``docs/security/trust-model.md``). It is parsed as
data, documents that declare a DTD or entities are refused before parsing, and
nothing in an item is ever treated as an instruction.
"""
from __future__ import annotations

import hashlib
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

NETWORK_ENV = "KAIZEN_WORLD_ALLOW_NETWORK"
FEED_SUFFIXES = (".xml", ".rss", ".atom")
MAX_FEED_BYTES = 5_000_000
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")


class FeedError(ValueError):
    """A feed file that could not be read or parsed."""


class NetworkDisabled(RuntimeError):
    """A network feed was asked for without the explicit opt-in."""


@dataclass(slots=True)
class FeedItem:
    title: str
    summary: str = ""
    link: str = ""
    published: datetime | None = None
    source: str = ""
    id: str = ""
    tags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.id:
            basis = self.link or f"{self.source}|{self.title}"
            self.id = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.summary}"


@runtime_checkable
class FeedSource(Protocol):
    name: str

    async def fetch(self) -> list[FeedItem]: ...


def _clean(text: str | None) -> str:
    if not text:
        return ""
    return _SPACE_RE.sub(" ", _TAG_RE.sub(" ", text)).strip()


def _local(tag: str) -> str:
    """``{namespace}name`` -> ``name``."""
    return tag.rsplit("}", 1)[-1]


def _child(node: ET.Element, *names: str) -> ET.Element | None:
    for child in node:
        if _local(child.tag) in names:
            return child
    return None


def _child_text(node: ET.Element, *names: str) -> str:
    child = _child(node, *names)
    return "".join(child.itertext()) if child is not None else ""


def parse_date(text: str) -> datetime | None:
    """RFC 822 (RSS) or ISO 8601 (Atom) to an aware UTC datetime, else None."""
    text = (text or "").strip()
    if not text:
        return None
    stamp: datetime | None
    try:
        stamp = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        stamp = None
    if stamp is None:
        try:
            stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def parse_feed(data: str, source: str = "") -> list[FeedItem]:
    """Items from an RSS 2.0 or Atom document. Raises :class:`FeedError`."""
    head = data[:4096].upper()
    if "<!DOCTYPE" in head or "<!ENTITY" in data.upper():
        raise FeedError(f"{source or 'feed'}: DTDs and entities are not accepted")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise FeedError(f"{source or 'feed'}: {exc}") from exc

    items: list[FeedItem] = []
    kind = _local(root.tag)
    if kind == "rss":
        channel = _child(root, "channel")
        feed_title = _clean(_child_text(channel, "title")) if channel is not None else ""
        for node in channel if channel is not None else []:
            if _local(node.tag) != "item":
                continue
            items.append(
                FeedItem(
                    title=_clean(_child_text(node, "title")),
                    summary=_clean(_child_text(node, "description", "summary")),
                    link=_child_text(node, "link").strip(),
                    published=parse_date(_child_text(node, "pubDate", "date")),
                    source=source or feed_title,
                    id=_child_text(node, "guid").strip(),
                    tags=[_clean(c.text) for c in node if _local(c.tag) == "category" and c.text],
                )
            )
    elif kind == "feed":  # Atom
        feed_title = _clean(_child_text(root, "title"))
        for node in root:
            if _local(node.tag) != "entry":
                continue
            link_node = _child(node, "link")
            link = link_node.get("href", "") if link_node is not None else ""
            items.append(
                FeedItem(
                    title=_clean(_child_text(node, "title")),
                    summary=_clean(_child_text(node, "summary", "content")),
                    link=link.strip(),
                    published=parse_date(_child_text(node, "published", "updated")),
                    source=source or feed_title,
                    id=_child_text(node, "id").strip(),
                    tags=[c.get("term", "") for c in node
                          if _local(c.tag) == "category" and c.get("term")],
                )
            )
    else:
        raise FeedError(f"{source or 'feed'}: not RSS or Atom (root <{kind}>)")
    return [item for item in items if item.title]


class FileFeedSource:
    """RSS/Atom files on disk: one file, or every feed file in a folder."""

    def __init__(self, path: str | Path, name: str | None = None) -> None:
        self.path = Path(path).expanduser()
        self.name = name or f"file:{self.path.name}"

    def _files(self) -> list[Path]:
        if self.path.is_dir():
            return sorted(p for p in self.path.iterdir() if p.suffix.lower() in FEED_SUFFIXES)
        return [self.path] if self.path.exists() else []

    async def fetch(self) -> list[FeedItem]:
        items: list[FeedItem] = []
        for file in self._files():
            if file.stat().st_size > MAX_FEED_BYTES:
                raise FeedError(f"{file.name}: larger than {MAX_FEED_BYTES} bytes")
            items.extend(parse_feed(file.read_text(encoding="utf-8"), source=file.stem))
        return items


def network_allowed() -> bool:
    return os.environ.get(NETWORK_ENV, "").strip().lower() in {"1", "true", "yes"}


class HttpFeedSource:
    """Placeholder for a real HTTP feed fetcher.

    Building one needs ``KAIZEN_WORLD_ALLOW_NETWORK=1``; without it this raises
    :class:`NetworkDisabled`, so no config path can start fetching by accident.
    With it, :meth:`fetch` still raises ``NotImplementedError``: the fetcher
    (timeouts, size caps, conditional GET, per-host rate limits) is not written.
    """

    def __init__(self, url: str, name: str | None = None) -> None:
        if not network_allowed():
            raise NetworkDisabled(
                f"network feeds are off; set {NETWORK_ENV}=1 to opt in ({url})"
            )
        self.url = url
        self.name = name or url

    async def fetch(self) -> list[FeedItem]:
        raise NotImplementedError("HTTP feed fetching is not built yet")
