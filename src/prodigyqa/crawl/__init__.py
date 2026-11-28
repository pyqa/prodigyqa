"""Crawl a site from its start pages and check what a page load alone can't.

``prodigyqa check URL --crawl`` follows the links on each page to other pages
on the same site, under the start page's folder, and gives every page it
reaches the full NFR check. Then two site-wide checks run:

* ``broken-links`` follows every link once. Broken links on your site fail;
  links to other sites that fail warn.
* ``spelling`` warns about words no dictionary knows, in the page's language
  (needs the ``crawl`` extra).

It replaces 1.x ``Spider`` and ``SpellChecker``.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from prodigyqa.config import CrawlConfig
from prodigyqa.crawl.links import Fetch, LinkStatus, check_links, http_status
from prodigyqa.crawl.site import Crawl, PageContent, crawl, normalize
from prodigyqa.crawl.spelling import (
    Dictionaries,
    check_spelling,
    default_dictionaries,
    read_words,
)
from prodigyqa.nfr.visit import redact_url
from prodigyqa.results import CheckResult

__all__ = [
    "Crawl",
    "LinkStatus",
    "PageContent",
    "check_links",
    "check_site",
    "check_spelling",
    "crawl",
    "http_status",
    "normalize",
]


def check_site(
    pages: Sequence[PageContent],
    settings: CrawlConfig,
    *,
    base: Path,
    fetch: Fetch | None = None,
    dictionaries: Dictionaries | None = None,
) -> list[CheckResult]:
    """The site-wide checks for the pages a crawl visited: broken links and spelling."""
    if not pages:
        return []
    target = redact_url(pages[0].url)
    if dictionaries is None:
        dictionaries = default_dictionaries(read_words(settings.words, base))
    return [
        check_links(
            pages, exclude=settings.exclude, external=settings.external, fetch=fetch, target=target
        ),
        check_spelling(pages, dictionaries, target=target),
    ]
