"""Crawling a real site in a real browser."""

from __future__ import annotations

from prodigyqa.config import CrawlConfig
from prodigyqa.nfr.browse import check_urls
from prodigyqa.results import Status


def test_a_crawl_checks_linked_pages_links_and_spelling(site_url: str) -> None:
    results = check_urls(
        [f"{site_url}/docs/index.html"], crawl=CrawlConfig(enabled=True, external=False)
    )
    visited = {c.target for c in results if c.name == "performance"}
    assert visited == {f"{site_url}/docs/index.html", f"{site_url}/docs/guide.html"}
    by_name = {c.name: c for c in results}
    links = by_name["broken-links"]
    assert links.status is Status.FAILED
    assert [f.rule for f in links.findings] == ["broken-link"]
    assert "/docs/missing.html returns 404" in links.findings[0].message
    spelling = by_name["spelling"]
    assert spelling.status is Status.WARNED
    assert "'pakage'" in spelling.findings[0].message
