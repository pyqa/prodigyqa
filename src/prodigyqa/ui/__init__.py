"""Browser testing on Playwright, with locators people (and screen readers) can read.

Use it through the ``ui`` pytest fixture:

.. code-block:: python

    def test_sign_in(ui):
        ui.open("https://example.com/login")
        ui.find(label="Email").fill("me@example.com")
        ui.find(role="button", name="Sign in").click()
        ui.expect(ui.find(text="Welcome")).to_be_visible()

``ui.page`` is the plain Playwright ``Page`` whenever you need more.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from prodigyqa.ui.locators import LocatorSpec, build_spec, from_legacy
from prodigyqa.ui.repository import LocatorFileError, LocatorNotFoundError, Locators

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page, Response

    from prodigyqa.files import File
    from prodigyqa.ui.downloads import Trigger
    from prodigyqa.ui.network import PlaywrightNetwork

__all__ = [
    "UI",
    "LocatorFileError",
    "LocatorNotFoundError",
    "LocatorSpec",
    "Locators",
    "build_spec",
    "from_legacy",
    "resolve",
]

VisitHook = Callable[["Page", "Response | None"], None]


def resolve(page: Page, spec: LocatorSpec) -> Locator:
    """Turn a :class:`LocatorSpec` into a Playwright ``Locator`` on ``page``."""
    match spec.kind:
        case "role":
            role = cast("Any", spec.value)  # Playwright types role as a Literal of ARIA roles
            return page.get_by_role(role, name=spec.name, exact=spec.exact)
        case "label":
            return page.get_by_label(spec.value, exact=spec.exact)
        case "placeholder":
            return page.get_by_placeholder(spec.value, exact=spec.exact)
        case "text":
            return page.get_by_text(spec.value, exact=spec.exact)
        case "test_id":
            return page.get_by_test_id(spec.value)
        case "css":
            return page.locator(f"css={spec.value}")
        case "xpath":
            return page.locator(f"xpath={spec.value}")


class UI:
    """A thin, friendly layer over a Playwright ``Page``.

    It adds three things and hides nothing: readable locators (including 1.x
    dicts), auto-waiting assertions through :meth:`expect`, and a hook that
    lets prodigyqa run its page-level NFR checks after every :meth:`open`.
    """

    def __init__(
        self,
        page: Page,
        *,
        on_visit: VisitHook | None = None,
        locators: Mapping[str, LocatorSpec] | None = None,
        downloads: Path | None = None,
    ) -> None:
        self._page = page
        self._on_visit = on_visit
        self._locators: Mapping[str, LocatorSpec] = locators if locators is not None else Locators()
        self._downloads = downloads
        self._network: PlaywrightNetwork | None = None

    def __getitem__(self, name: str) -> Locator:
        """Find an element by its name in your locator files: ``ui["login.submit"]``.

        Raises:
            LocatorNotFoundError: If no locator has that name; the message suggests close ones.
        """
        return resolve(self._page, self._locators[name])

    @property
    def locators(self) -> Mapping[str, LocatorSpec]:
        """The named locators loaded from ``locators`` in ``[tool.prodigyqa]``."""
        return self._locators

    @property
    def page(self) -> Page:
        """The underlying Playwright ``Page``."""
        return self._page

    @property
    def network(self) -> PlaywrightNetwork:
        """The page's network calls: watch them, wait for one, or fake the answers.

        .. code-block:: python

            ui.network.fake("/api/items", status=503)
            ui.open("https://shop.example/items")
            ui.expect(ui.find(text="Try again later")).to_be_visible()
        """
        if self._network is None:
            from prodigyqa.ui.network import PlaywrightNetwork

            self._network = PlaywrightNetwork(self._page)
            self._network._start()
        return self._network

    def open(self, url: str, *, wait_until: str = "load") -> Response | None:
        """Go to ``url`` and wait for it to load.

        When NFR checks are on (``prodigyqa check`` or ``--qa-nfr``), the page is
        checked for accessibility, performance, security and reliability here.
        """
        response = self._page.goto(url, wait_until=cast("Any", wait_until))
        if self._on_visit is not None:
            self._on_visit(self._page, response)
        return response

    def find(
        self,
        target: str | Mapping[str, str] | None = None,
        *,
        role: str | None = None,
        name: str | None = None,
        label: str | None = None,
        placeholder: str | None = None,
        text: str | None = None,
        test_id: str | None = None,
        css: str | None = None,
        xpath: str | None = None,
        exact: bool = False,
    ) -> Locator:
        """Find an element. Give exactly one way to find it.

        Args:
            target: Text to find, or a 1.x locator dict.
            role: An ARIA role such as ``"button"`` or ``"link"``; pair it with ``name``.
            name: The accessible name that goes with ``role``.
            label: The text of a form field's label.
            placeholder: A form field's placeholder.
            text: Visible text.
            test_id: The value of ``data-testid``.
            css: A CSS selector, as a last resort.
            xpath: An XPath, as a last resort.
            exact: Match text, labels and names exactly instead of by substring.

        Returns:
            A Playwright ``Locator``, which auto-waits when you act on it.
        """
        spec = build_spec(
            target,
            role=role,
            name=name,
            label=label,
            placeholder=placeholder,
            text=text,
            test_id=test_id,
            css=css,
            xpath=xpath,
            exact=exact,
        )
        return resolve(self._page, spec)

    @staticmethod
    def expect(locator: Locator) -> Any:
        """Auto-waiting assertions, such as ``ui.expect(button).to_be_enabled()``."""
        from playwright.sync_api import expect

        return expect(locator)

    def download(self, trigger: Trigger, *, timeout: float | None = None) -> File:
        """Click ``trigger`` (or call it), wait for the file it downloads, and return it.

        .. code-block:: python

            invoice = ui.download(ui.find(role="link", name="Download invoice"))
            invoice.expect_type("pdf").expect_text("Total 99.50")

        Args:
            trigger: The element that starts the download, or a function that does.
            timeout: Seconds to wait for the download to start (default 30).

        Returns:
            The saved :class:`~prodigyqa.files.File`, in the test's own folder.
        """
        from prodigyqa.ui.downloads import playwright_download

        return playwright_download(self._page, trigger, self._downloads, timeout)
