"""Which pages belong to the site, and walking them breadth first."""

from __future__ import annotations

import fnmatch
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from urllib.parse import urldefrag, urlsplit, urlunsplit

from prodigyqa.results import CheckResult

_FOLLOW = ("http", "https")


@dataclass(frozen=True, slots=True)
class PageContent:
    """What a crawl needs from one page, besides its NFR checks.

    The text is used for the spelling check and then dropped; it never reaches
    the report.

    Attributes:
        url: The page's address, without its fragment.
        status: The HTTP status of the page itself, if known.
        links: Absolute addresses of the page's links (``a`` and ``area``).
        text: The page's visible text.
        lang: The page's ``lang`` attribute, like ``"en-GB"``.
    """

    url: str
    status: int | None = None
    links: tuple[str, ...] = ()
    text: str = ""
    lang: str = ""


Loaded = tuple[list[CheckResult], PageContent | None]
"""What loading one page returns: its NFR checks, and its content (None if it didn't load)."""


def normalize(url: str) -> str:
    """Drop the fragment and lower-case the scheme and host, so one page is one address."""
    url, _fragment = urldefrag(url.strip())
    parts = urlsplit(url)
    path = parts.path or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def is_web(url: str) -> bool:
    """Whether a link is an ``http`` or ``https`` address (not ``mailto:`` or ``javascript:``)."""
    return urlsplit(url).scheme.lower() in _FOLLOW


@dataclass(frozen=True, slots=True)
class Scope:
    """The part of a site a crawl may visit: the start page's origin, under its folder."""

    origin: tuple[str, str]
    folder: str

    @classmethod
    def of(cls, start: str) -> Scope:
        """The scope of a crawl that starts at ``start``."""
        parts = urlsplit(normalize(start))
        folder = parts.path.rsplit("/", 1)[0] + "/"
        return cls((parts.scheme, parts.netloc), folder)

    def same_site(self, url: str) -> bool:
        """Whether ``url`` is on the same origin as the start page."""
        parts = urlsplit(url)
        return (parts.scheme, parts.netloc) == self.origin

    def contains(self, url: str) -> bool:
        """Whether a crawl should visit ``url``."""
        return self.same_site(url) and urlsplit(url).path.startswith(self.folder)


def excluded(url: str, patterns: Sequence[str]) -> bool:
    """Whether ``url`` matches one of the ``exclude`` glob patterns (whole URL or path)."""
    path = urlsplit(url).path
    return any(fnmatch.fnmatch(url, p) or fnmatch.fnmatch(path, p) for p in patterns)


@dataclass(slots=True)
class Crawl:
    """The result of a crawl: every page's checks and content, in visiting order."""

    checks: list[CheckResult] = field(default_factory=list)
    pages: list[PageContent] = field(default_factory=list)
    skipped: int = 0
    """Same-site pages found but not visited because ``max_pages`` was reached."""


def _missing(page: PageContent) -> bool:
    return page.status is not None and page.status >= 400


def crawl(
    starts: Iterable[str],
    load: Callable[[str], Loaded],
    *,
    max_pages: int = 25,
    exclude: Sequence[str] = (),
) -> Crawl:
    """Visit the start pages, then the pages they link to, breadth first.

    Only pages on the start page's origin, under its folder, are visited, up to
    ``max_pages`` in all. Start pages are always visited.
    """
    result = Crawl()
    queue: deque[tuple[str, Scope]] = deque()
    seen: set[str] = set()
    for start in starts:
        url = normalize(start)
        if url not in seen:
            seen.add(url)
            queue.append((url, Scope.of(url)))
    starting = len(queue)
    start_urls = set(seen)
    found_beyond: set[str] = set()
    while queue:
        url, scope = queue.popleft()
        checks, content = load(url)
        if content is not None and url not in start_urls and _missing(content):
            # A linked page that isn't there: the broken-links check reports it,
            # so the server's error page gets no checks, links or spelling of its own.
            result.pages.append(PageContent(content.url, content.status))
            continue
        result.checks.extend(checks)
        if content is None:
            continue
        result.pages.append(content)
        for link in content.links:
            target = normalize(link)
            if target in seen or not is_web(target) or not scope.contains(target):
                continue
            if excluded(target, exclude):
                continue
            if len(seen) >= max(max_pages, starting):
                found_beyond.add(target)
                continue
            seen.add(target)
            queue.append((target, scope))
    result.skipped = len(found_beyond - seen)
    return result
