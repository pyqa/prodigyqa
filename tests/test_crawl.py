"""Crawling, broken links and spelling, without a browser."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from prodigyqa.config import ConfigError, CrawlConfig, load_config
from prodigyqa.crawl import (
    LinkStatus,
    PageContent,
    check_links,
    check_site,
    check_spelling,
    crawl,
    http_status,
    normalize,
)
from prodigyqa.crawl import links as links_module
from prodigyqa.crawl.site import Scope, excluded
from prodigyqa.crawl.spelling import (
    Dictionary,
    default_dictionaries,
    language_of,
    read_words,
    words_to_check,
)
from prodigyqa.results import Category, CheckResult, Severity, Status

SITE = "https://shop.example/docs/"


def _site(pages: dict[str, list[str]]) -> dict[str, PageContent]:
    return {
        url: PageContent(url, 200, tuple(links), text="", lang="en") for url, links in pages.items()
    }


def _loader(site: dict[str, PageContent], visited: list[str]):  # type: ignore[no-untyped-def]
    def load(url: str) -> tuple[list[CheckResult], PageContent | None]:
        visited.append(url)
        check = CheckResult("performance", Category.PERFORMANCE, Status.PASSED, target=url)
        return [check], site.get(url)

    return load


# --- which pages a crawl visits ---------------------------------------------


def test_normalize_drops_the_fragment_and_lowercases_the_host() -> None:
    assert normalize("HTTPS://Shop.Example/a#top") == "https://shop.example/a"
    assert normalize("https://shop.example") == "https://shop.example/"
    assert normalize("https://shop.example/a?x=1") == "https://shop.example/a?x=1"


def test_scope_is_the_start_pages_folder_on_its_origin() -> None:
    scope = Scope.of("https://shop.example/docs/index.html")
    assert scope.contains("https://shop.example/docs/guide/a.html")
    assert not scope.contains("https://shop.example/blog/")
    assert not scope.contains("http://shop.example/docs/")
    assert scope.same_site("https://shop.example/blog/")


def test_exclude_patterns_match_the_url_or_its_path() -> None:
    assert excluded("https://shop.example/admin/users", ["/admin/*"])
    assert excluded("https://shop.example/a.pdf", ["*.pdf"])
    assert not excluded("https://shop.example/docs/", ["/admin/*"])


def test_a_crawl_visits_linked_pages_in_the_folder_breadth_first() -> None:
    site = _site(
        {
            SITE: [f"{SITE}a", f"{SITE}b#part", "https://shop.example/blog/", "mailto:x@y.z"],
            f"{SITE}a": [f"{SITE}c", SITE],
            f"{SITE}b": [f"{SITE}a"],
            f"{SITE}c": ["https://other.example/"],
        }
    )
    visited: list[str] = []
    result = crawl([SITE], _loader(site, visited))
    assert visited == [SITE, f"{SITE}a", f"{SITE}b", f"{SITE}c"]
    assert [p.url for p in result.pages] == visited
    assert len(result.checks) == 4
    assert result.skipped == 0


def test_a_crawl_stops_at_max_pages_and_counts_what_it_left() -> None:
    site = _site({SITE: [f"{SITE}{n}" for n in range(5)]})
    visited: list[str] = []
    result = crawl([SITE], _loader(site, visited), max_pages=3)
    assert visited == [SITE, f"{SITE}0", f"{SITE}1"]
    assert result.skipped == 3


def test_a_crawl_always_visits_every_start_page_and_skips_excluded_ones() -> None:
    site = _site({SITE: [f"{SITE}private/x", f"{SITE}ok"], f"{SITE}other": []})
    visited: list[str] = []
    crawl(
        [SITE, f"{SITE}other", SITE], _loader(site, visited), max_pages=1, exclude=["*/private/*"]
    )
    assert visited == [SITE, f"{SITE}other"]


def test_a_page_that_does_not_load_keeps_its_checks_but_is_not_followed() -> None:
    visited: list[str] = []
    result = crawl([SITE], _loader({}, visited))
    assert visited == [SITE]
    assert result.pages == []
    assert len(result.checks) == 1


def test_a_linked_page_that_is_missing_gets_no_checks_of_its_own() -> None:
    missing = PageContent(f"{SITE}gone", 404, (f"{SITE}beyond",), text="Not found")
    site = {**_site({SITE: [f"{SITE}gone"]}), f"{SITE}gone": missing}
    visited: list[str] = []
    result = crawl([SITE], _loader(site, visited))
    assert visited == [SITE, f"{SITE}gone"]  # not followed further
    assert [c.target for c in result.checks] == [SITE]  # broken-links reports the 404
    assert result.pages[-1] == PageContent(f"{SITE}gone", 404)  # no text to spell-check


def test_a_missing_start_page_keeps_its_checks() -> None:
    site = {SITE: PageContent(SITE, 404, (), text="Not found")}
    result = crawl([SITE], _loader(site, []))
    assert [c.target for c in result.checks] == [SITE]


# --- broken links ------------------------------------------------------------


def _fetch(statuses: dict[str, LinkStatus], asked: list[str] | None = None):  # type: ignore[no-untyped-def]
    def fetch(url: str) -> LinkStatus:
        if asked is not None:
            asked.append(url)
        return statuses.get(url, LinkStatus(200))

    return fetch


def test_links_that_all_work_pass() -> None:
    pages = [PageContent(SITE, 200, (f"{SITE}a", "https://other.example/"))]
    result = check_links(pages, fetch=_fetch({}), target=SITE)
    assert result.status is Status.PASSED
    assert result.category is Category.RELIABILITY
    assert result.message == "All 2 links followed work."


def test_a_broken_link_on_your_site_fails_and_says_where_it_is() -> None:
    pages = [
        PageContent(SITE, 200, (f"{SITE}gone",)),
        PageContent(f"{SITE}a", 200, (f"{SITE}gone",)),
    ]
    result = check_links(pages, fetch=_fetch({f"{SITE}gone": LinkStatus(404)}))
    assert result.status is Status.FAILED
    [finding] = result.findings
    assert finding.rule == "broken-link"
    assert finding.severity is Severity.SERIOUS
    assert finding.message == f"{SITE}gone returns 404."
    assert finding.where == f"linked from {SITE}, {SITE}a"


def test_a_broken_link_to_another_site_only_warns() -> None:
    pages = [PageContent(SITE, 200, ("https://other.example/x",))]
    result = check_links(
        pages, fetch=_fetch({"https://other.example/x": LinkStatus(None, "timed out")})
    )
    assert result.status is Status.WARNED
    assert result.findings[0].rule == "broken-external-link"
    assert result.findings[0].message == "https://other.example/x fails: timed out."


def test_other_sites_refusing_robots_is_not_reported_as_broken() -> None:
    pages = [PageContent(SITE, 200, ("https://social.example/p",))]
    result = check_links(pages, fetch=_fetch({"https://social.example/p": LinkStatus(999)}))
    assert result.status is Status.PASSED
    assert result.metrics["unverified"] == 1


def test_visited_pages_are_not_fetched_again_and_external_links_can_be_skipped() -> None:
    asked: list[str] = []
    pages = [
        PageContent(SITE, 200, (f"{SITE}a", "https://other.example/")),
        PageContent(f"{SITE}a", 404, ()),
    ]
    result = check_links(pages, external=False, fetch=_fetch({}, asked))
    assert asked == []
    assert result.status is Status.FAILED  # the visited page's own 404


def test_link_secrets_never_reach_the_report() -> None:
    pages = [PageContent(SITE, 200, (f"{SITE}reset?token=abc",))]
    result = check_links(pages, fetch=_fetch({f"{SITE}reset?token=abc": LinkStatus(500)}))
    assert "token" not in result.findings[0].message


def test_only_so_many_links_are_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(links_module, "MAX_LINKS", 2)
    pages = [PageContent(SITE, 200, tuple(f"{SITE}{n}" for n in range(5)))]
    result = check_links(pages, fetch=_fetch({}))
    assert result.metrics["not_checked"] == 3
    assert "3 more weren't followed" in result.message


@pytest.fixture
def server() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self) -> None:
            if self.path == "/no-head":
                self.send_response(405)
            else:
                self.send_response(200 if self.path == "/ok" else 404)
            self.end_headers()

        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_http_status_follows_links_with_head_then_get(server: str) -> None:
    assert http_status(f"{server}/ok") == LinkStatus(200)
    assert http_status(f"{server}/gone") == LinkStatus(404)
    assert http_status(f"{server}/no-head") == LinkStatus(200)


def test_http_status_reports_a_dead_host() -> None:
    result = http_status("http://127.0.0.1:9/", timeout_s=2)
    assert result.status is None
    assert result.error


# --- spelling ----------------------------------------------------------------


def test_words_to_check_skips_names_codes_and_short_words() -> None:
    text = "Welcome to Acme. Our iPhone app costs $5 via API v2 and isn't slow. Shop\u2019s open"
    assert words_to_check(text) == [
        "Welcome",
        "Our",
        "app",
        "costs",
        "via",
        "and",
        "slow",
        "Shop",
        "open",
    ]


def test_language_of_reads_the_primary_language() -> None:
    assert language_of("en-GB") == "en"
    assert language_of("pt_BR") == "pt"
    assert language_of("") == "en"


def test_read_words_takes_words_and_word_files(tmp_path: Path) -> None:
    (tmp_path / "words.txt").write_text("Acme\n\n  Zorp  \n", "utf-8")
    assert read_words(["prodigyqa", "words.txt"], tmp_path) == ["prodigyqa", "Acme", "Zorp"]


def test_read_words_says_which_file_is_missing(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"missing\.txt"):
        read_words(["missing.txt"], tmp_path)


def _dictionaries(*extra: str):  # type: ignore[no-untyped-def]
    found = default_dictionaries(extra)
    assert found is not None
    return found


def test_typos_warn_with_a_suggestion_and_never_fail() -> None:
    pages = [
        PageContent(
            f"{SITE}a", text="Add it to your shoping cart. The shoping is easy.", lang="en"
        ),
        PageContent(f"{SITE}b", text="Thanks for the recieve.", lang="en-US"),
    ]
    result = check_spelling(pages, _dictionaries(), target=SITE)
    assert result.status is Status.WARNED
    assert result.category is Category.CONTENT
    assert not result.gate
    first = result.findings[0]
    assert first.message == "'shoping' isn't in the dictionary (2 time(s))."
    assert first.hint.startswith("Did you mean")
    assert first.where == f"{SITE}a"
    assert result.metrics == {"pages": 2.0, "unknown_words": 2.0}


def test_project_words_are_accepted() -> None:
    pages = [PageContent(SITE, text="Try the zorpify button.", lang="en")]
    assert check_spelling(pages, _dictionaries("Zorpify")).status is Status.PASSED


def test_pages_in_a_language_without_a_dictionary_are_skipped() -> None:
    pages = [PageContent(SITE, text="Bonjour tout le monde", lang="ja")]
    result = check_spelling(pages, _dictionaries())
    assert result.status is Status.SKIPPED
    assert "ja" in result.message


def test_spelling_is_skipped_with_the_install_line_without_the_extra() -> None:
    result = check_spelling([PageContent(SITE, text="x")], None)
    assert result.status is Status.SKIPPED
    assert "prodigyqa[crawl]" in result.hint


def test_dictionary_suggests_nothing_for_a_known_word() -> None:
    assert Dictionary("en").suggest("shop") is None


# --- the site checks together, and the config --------------------------------


def test_check_site_runs_links_and_spelling_for_the_crawled_pages(tmp_path: Path) -> None:
    (tmp_path / "words.txt").write_text("zorp\n", "utf-8")
    pages = [PageContent(SITE, 200, (f"{SITE}x",), text="The zorp works.", lang="en")]
    results = check_site(
        pages, CrawlConfig(enabled=True, words=("words.txt",)), base=tmp_path, fetch=_fetch({})
    )
    assert [(r.name, r.status) for r in results] == [
        ("broken-links", Status.PASSED),
        ("spelling", Status.PASSED),
    ]
    assert check_site([], CrawlConfig(), base=tmp_path) == []


def test_crawl_config_from_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.prodigyqa.crawl]\n"
        'max_pages = 10\nwords = ["Acme"]\nexclude = ["/admin/*"]\nexternal = false\n',
        "utf-8",
    )
    config = load_config(tmp_path)
    assert config.crawl == CrawlConfig(
        enabled=True, max_pages=10, words=("Acme",), exclude=("/admin/*",), external=False
    )
    assert not CrawlConfig().enabled


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("crawl = 1", "crawl must be a table"),
        ("[tool.prodigyqa.crawl]\npages = 3", "unknown crawl key"),
        ("[tool.prodigyqa.crawl]\nmax_pages = 0", "max_pages"),
        ("[tool.prodigyqa.crawl]\nexternal = 'no'", "external"),
        ("[tool.prodigyqa.crawl]\nwords = 3", "crawl.words"),
    ],
)
def test_bad_crawl_config_says_how_to_fix_it(tmp_path: Path, body: str, message: str) -> None:
    text = body if body.startswith("[") else f"[tool.prodigyqa]\n{body}"
    (tmp_path / "pyproject.toml").write_text(text, "utf-8")
    with pytest.raises(ConfigError, match=message):
        load_config(tmp_path)
