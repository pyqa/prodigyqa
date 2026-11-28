"""Non-functional checks that run on every page a test or ``prodigyqa check`` visits.

One page load gives all of them their evidence (a :class:`PageVisit`), so
checking every NFR costs one visit, not one tool per NFR. The checks themselves
are pure functions of that evidence, which keeps them fast to test and easy to
extend.
"""

from prodigyqa.nfr.checks import Thresholds, check_page, planned_checks
from prodigyqa.nfr.visit import CookieInfo, PageVisit, RequestIssue

__all__ = [
    "CookieInfo",
    "PageVisit",
    "RequestIssue",
    "Thresholds",
    "check_page",
    "planned_checks",
]
