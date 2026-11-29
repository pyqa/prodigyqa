"""The broken-links check: every link on every crawled page, followed once."""

from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from prodigyqa import __version__
from prodigyqa.crawl.site import PageContent, Scope, excluded, is_web, normalize
from prodigyqa.nfr.visit import redact_url
from prodigyqa.results import Category, CheckResult, Finding, Severity, Status

MAX_LINKS = 300
"""Links followed per run, beyond the pages the crawl visited."""

USER_AGENT = f"prodigyqa/{__version__} (link check; +https://github.com/pyqa/prodigyqa)"

_UNVERIFIABLE = {401, 403, 429, 999}
"""What sites answer to automated requests they don't serve. It says nothing about the link."""


@dataclass(frozen=True, slots=True)
class LinkStatus:
    """What following one link returned: an HTTP status, or the network error."""

    status: int | None
    error: str = ""


Fetch = Callable[[str], LinkStatus]


def http_status(url: str, timeout_s: float = 10.0) -> LinkStatus:
    """Follow ``url`` with HEAD (GET when HEAD isn't allowed) and return the final status."""
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(  # noqa: S310 - is_web() allows only http(s)
            url, method=method, headers={"User-Agent": USER_AGENT}
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310
                return LinkStatus(int(response.status))
        except urllib.error.HTTPError as exc:
            exc.close()  # the error holds the open response; close it, or Python warns later
            if method == "HEAD" and exc.code in {403, 405, 501}:
                continue  # some servers refuse HEAD but answer GET
            return LinkStatus(exc.code)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            return LinkStatus(None, str(reason))
    return LinkStatus(None, "no answer")  # pragma: no cover - the loop always returns


def check_links(
    pages: Sequence[PageContent],
    *,
    exclude: Sequence[str] = (),
    external: bool = True,
    fetch: Fetch | None = None,
    target: str = "",
) -> CheckResult:
    """Find links that lead nowhere.

    Pages the crawl visited already have a status. Every other link is followed
    once. A broken link on the same site fails; one to another site warns,
    because other sites can change without you.
    """
    fetch = fetch or http_status
    known = {p.url: LinkStatus(p.status) for p in pages if p.status is not None}
    linked_from: dict[str, list[str]] = {}
    for page in pages:
        for link in page.links:
            url = normalize(link)
            if is_web(url) and not excluded(url, exclude):
                linked_from.setdefault(url, [])
                if page.url not in linked_from[url]:
                    linked_from[url].append(page.url)
    scopes = [Scope.of(p.url) for p in pages]

    def internal(url: str) -> bool:
        return any(s.same_site(url) for s in scopes)

    to_fetch = [u for u in linked_from if u not in known and (external or internal(u))]
    over = max(0, len(to_fetch) - MAX_LINKS)
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = dict(
            zip(to_fetch[:MAX_LINKS], pool.map(fetch, to_fetch[:MAX_LINKS]), strict=True)
        )
    statuses = {**fetched, **known}

    findings: list[Finding] = []
    unverified = 0
    for url, sources in linked_from.items():
        got = statuses.get(url)
        if got is None:
            continue
        broken = got.status is None or got.status >= 400
        if not broken:
            continue
        ours = internal(url)
        if not ours and got.status in _UNVERIFIABLE:
            unverified += 1
            continue
        what = f"returns {got.status}" if got.status is not None else f"fails: {got.error}"
        where = ", ".join(redact_url(s) for s in sources[:3])
        more = f" and {len(sources) - 3} more" if len(sources) > 3 else ""
        findings.append(
            Finding(
                "broken-link" if ours else "broken-external-link",
                f"{redact_url(url)} {what}.",
                Severity.SERIOUS if ours else Severity.MODERATE,
                hint="Fix the link or the page it points to."
                if ours
                else "Update or remove the link; the other site moved or dropped the page.",
                where=f"linked from {where}{more}",
            )
        )
    findings.sort(key=lambda f: (-f.severity.rank, f.message))
    checked = sum(1 for url in linked_from if url in statuses)
    metrics = {
        "links": float(len(linked_from)),
        "checked": float(checked),
        "broken": float(len(findings)),
        "unverified": float(unverified),
        "not_checked": float(over),
    }
    worst = max((f.severity.rank for f in findings), default=-1)
    status = (
        Status.FAILED
        if worst >= Severity.SERIOUS.rank
        else Status.WARNED
        if findings
        else Status.PASSED
    )
    note = f" {over} more weren't followed (limit {MAX_LINKS})." if over else ""
    return CheckResult(
        "broken-links",
        Category.RELIABILITY,
        status,
        target=target,
        message=(
            f"{len(findings)} broken link(s) out of {checked} followed.{note}"
            if findings
            else f"All {checked} links followed work.{note}"
        ),
        hint="Broken links on your own site fail; ones to other sites warn." if findings else "",
        metrics=metrics,
        findings=findings,
    )
