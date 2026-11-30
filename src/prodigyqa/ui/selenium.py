"""Selenium as a second browser backend, with the same ``ui`` you use on Playwright.

Set ``backend = "selenium"`` in ``[tool.prodigyqa]`` (or pass ``--qa-backend
selenium``) and the ``ui`` fixture drives Chrome, Firefox or Edge through
Selenium, on this machine or on a Selenium Grid. Tests don't change:

.. code-block:: python

    def test_sign_in(ui):
        ui.open("https://example.com/login")
        ui.find(label="Email").fill("me@example.com")
        ui.find(role="button", name="Sign in").click()
        ui.expect(ui.find(text="Welcome")).to_be_visible()

Every element waits until it is ready before it acts, and finding more than one
element is an error that names ``.first``, ``.last`` and ``.nth()``, so a test
never clicks the wrong button. ``ui.driver`` is the plain Selenium ``WebDriver``.
"""

from __future__ import annotations

import os
import re
import string
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from prodigyqa.config import SeleniumConfig
from prodigyqa.ui.locators import LocatorSpec, build_spec
from prodigyqa.ui.repository import Locators

if TYPE_CHECKING:
    from selenium.webdriver.remote.webdriver import WebDriver
    from selenium.webdriver.remote.webelement import WebElement

    from prodigyqa.files import File
    from prodigyqa.ui.downloads import Trigger
    from prodigyqa.ui.network import SeleniumNetwork

__all__ = [
    "INSTALL_HINT",
    "Element",
    "ElementError",
    "Expect",
    "PageExpect",
    "SeleniumUI",
    "start_driver",
]

INSTALL_HINT = "The Selenium backend needs the selenium extra: pip install 'prodigyqa[selenium]'"

_POLL_S = 0.1

Matcher = str | re.Pattern[str]
SeleniumVisitHook = Callable[["WebDriver"], None]


class ElementError(AssertionError):
    """An element wasn't there, wasn't ready in time, or matched more than one element."""


def _remote_url(url: str) -> str:
    try:
        return string.Template(url).substitute(os.environ)
    except KeyError as exc:
        msg = (
            f"selenium.remote_url uses ${{{exc.args[0]}}}, which your environment doesn't set. "
            "Set it before the run, for example in your CI secrets."
        )
        raise ElementError(msg) from None


_SAVE_WITHOUT_ASKING = ",".join(
    [
        "application/pdf",
        "application/octet-stream",
        "application/zip",
        "application/json",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel",
        "text/csv",
        "text/plain",
    ]
)


def _save_downloads(options: Any, browser: str, downloads: Path) -> None:
    """Save every download in ``downloads`` without asking, PDFs included."""
    if browser == "firefox":
        options.set_preference("browser.download.folderList", 2)
        options.set_preference("browser.download.dir", str(downloads))
        options.set_preference("browser.download.useDownloadDir", True)
        options.set_preference("browser.download.manager.showWhenStarting", False)
        options.set_preference("browser.helperApps.neverAsk.saveToDisk", _SAVE_WITHOUT_ASKING)
        options.set_preference("pdfjs.disabled", True)
        return
    options.add_experimental_option(
        "prefs",
        {
            "download.default_directory": str(downloads),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "plugins.always_open_pdf_externally": True,
        },
    )


def start_driver(settings: SeleniumConfig, *, downloads: Path | None = None) -> WebDriver:
    """Start the browser ``settings`` describe, with WebDriver BiDi on.

    BiDi is what lets the NFR checks see the page's requests and console, as
    they do on Playwright. Selenium Manager finds or downloads the driver.

    Args:
        settings: ``[tool.prodigyqa.selenium]``.
        downloads: The folder to save downloads in, for ``ui.download()``. On a
            Selenium Grid, the Grid keeps them and ``ui.download()`` fetches them.
    """
    from selenium import webdriver

    options: Any
    match settings.browser:
        case "firefox":
            options = webdriver.FirefoxOptions()
            if settings.headless:
                options.add_argument("-headless")
        case "edge":
            options = webdriver.EdgeOptions()
            if settings.headless:
                options.add_argument("--headless=new")
        case _:
            options = webdriver.ChromeOptions()
            if settings.headless:
                options.add_argument("--headless=new")
    options.enable_bidi = True
    if downloads is not None:
        if settings.remote_url:
            options.enable_downloads = True
        else:
            downloads.mkdir(parents=True, exist_ok=True)
            _save_downloads(options, settings.browser, downloads)
    if settings.remote_url:
        return webdriver.Remote(command_executor=_remote_url(settings.remote_url), options=options)
    match settings.browser:
        case "firefox":
            return webdriver.Firefox(options=options)
        case "edge":
            return webdriver.Edge(options=options)
        case _:
            return webdriver.Chrome(options=options)


_FIND_JS = r"""
const [kind, value, name, exact, scopes] = arguments;
const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
const matches = (actual, wanted) => {
  if (wanted === null || wanted === undefined) return true;
  const a = norm(actual);
  const w = norm(wanted);
  return exact ? a === w : a.toLowerCase().includes(w.toLowerCase());
};
const hidden = (el) => {
  for (let e = el; e; e = e.parentElement) {
    if (e.getAttribute && e.getAttribute('aria-hidden') === 'true') return true;
  }
  const s = getComputedStyle(el);
  if (s.visibility === 'hidden' || s.display === 'none') return true;
  const r = el.getBoundingClientRect();
  return r.width === 0 && r.height === 0 && s.display !== 'contents';
};
const textOf = (node) => {
  let out = '';
  for (const child of node.childNodes) {
    if (child.nodeType === Node.TEXT_NODE) out += child.data;
    else if (child.nodeType === Node.ELEMENT_NODE) {
      const tag = child.tagName.toLowerCase();
      if (['script', 'style', 'template', 'noscript'].includes(tag)) continue;
      if (child.getAttribute('aria-hidden') === 'true') continue;
      if (tag === 'img') out += ' ' + (child.getAttribute('alt') || '') + ' ';
      else out += ' ' + textOf(child) + ' ';
    }
  }
  return out;
};
const INPUT_ROLES = {
  button: 'button', submit: 'button', reset: 'button', image: 'button',
  checkbox: 'checkbox', radio: 'radio', range: 'slider', number: 'spinbutton',
  search: 'searchbox', email: 'textbox', tel: 'textbox', text: 'textbox', url: 'textbox',
  password: 'textbox',
};
const TAG_ROLES = {
  button: 'button', textarea: 'textbox', option: 'option', ul: 'list', ol: 'list',
  li: 'listitem', nav: 'navigation', main: 'main', table: 'table', tr: 'row',
  td: 'cell', th: 'columnheader', dialog: 'dialog', article: 'article',
  aside: 'complementary', progress: 'progressbar', h1: 'heading', h2: 'heading',
  h3: 'heading', h4: 'heading', h5: 'heading', h6: 'heading', summary: 'button',
  fieldset: 'group', details: 'group', hr: 'separator',
};
const roleOf = (el) => {
  const explicit = norm(el.getAttribute('role')).split(' ')[0];
  if (explicit) return explicit;
  const tag = el.tagName.toLowerCase();
  if (tag === 'a' || tag === 'area') return el.hasAttribute('href') ? 'link' : '';
  if (tag === 'input') return INPUT_ROLES[(el.getAttribute('type') || 'text').toLowerCase()] || '';
  if (tag === 'select') return el.multiple || el.size > 1 ? 'listbox' : 'combobox';
  if (tag === 'img') return el.getAttribute('alt') === '' ? 'presentation' : 'img';
  if (tag === 'header' && !el.closest('article, aside, main, nav, section')) return 'banner';
  if (tag === 'footer' && !el.closest('article, aside, main, nav, section')) return 'contentinfo';
  if (tag === 'form') return el.hasAttribute('aria-label') ? 'form' : '';
  if (tag === 'section') return el.hasAttribute('aria-label') ? 'region' : '';
  return TAG_ROLES[tag] || '';
};
const FROM_CONTENT = new Set([
  'button', 'link', 'heading', 'checkbox', 'radio', 'option', 'tab', 'menuitem', 'cell',
  'columnheader', 'rowheader', 'listitem', 'switch', 'treeitem', 'tooltip', 'row',
  'menuitemcheckbox', 'menuitemradio',
]);
const labelsOf = (el) => {
  const found = [];
  const by = el.getAttribute('aria-labelledby');
  if (by) {
    const text = by.split(/\s+/).map((id) => document.getElementById(id))
      .filter(Boolean).map(textOf).join(' ');
    if (norm(text)) found.push(text);
  }
  if (norm(el.getAttribute('aria-label'))) found.push(el.getAttribute('aria-label'));
  if (el.labels) for (const label of el.labels) found.push(textOf(label));
  return found;
};
const nameOf = (el, role) => {
  const labels = labelsOf(el);
  if (labels.length) return norm(labels[0]);
  const tag = el.tagName.toLowerCase();
  const type = (el.getAttribute('type') || '').toLowerCase();
  if (tag === 'input' && ['button', 'submit', 'reset'].includes(type)) {
    return norm(el.value || { submit: 'Submit', reset: 'Reset' }[type] || '');
  }
  if (tag === 'input' && type === 'image') return norm(el.getAttribute('alt') || el.value);
  if (tag === 'img' || tag === 'area') return norm(el.getAttribute('alt') || el.title);
  if (FROM_CONTENT.has(role)) {
    const text = norm(textOf(el));
    if (text) return text;
  }
  return norm(el.title || el.getAttribute('placeholder'));
};
const all = [];
for (const scope of scopes || [document]) {
  for (const el of scope.querySelectorAll('*')) all.push(el);
}
let found;
switch (kind) {
  case 'role':
    found = all.filter((el) => roleOf(el) === value && !hidden(el)
      && (name === null || matches(nameOf(el, value), name)));
    break;
  case 'label':
    found = all.filter((el) => labelsOf(el).some((t) => matches(t, value)));
    break;
  case 'placeholder':
    found = all.filter((el) => el.hasAttribute('placeholder')
      && matches(el.getAttribute('placeholder'), value));
    break;
  case 'test_id':
    found = all.filter((el) => el.getAttribute('data-testid') === value);
    break;
  default: {
    const own = (el) => {
      const tag = el.tagName.toLowerCase();
      if (['script', 'style', 'head', 'title', 'template', 'noscript', 'html'].includes(tag)) {
        return false;
      }
      if (tag === 'input' && ['button', 'submit', 'reset'].includes(el.type)) {
        return matches(el.value, value);
      }
      return matches(textOf(el), value);
    };
    const hits = new Set(all.filter(own));
    found = [...hits].filter((el) => ![...el.children].some((c) => hits.has(c)));
  }
}
return [...new Set(found)];
"""


_KEYS = {
    "enter": "ENTER",
    "tab": "TAB",
    "escape": "ESCAPE",
    "backspace": "BACKSPACE",
    "delete": "DELETE",
    "space": "SPACE",
    "arrowup": "ARROW_UP",
    "arrowdown": "ARROW_DOWN",
    "arrowleft": "ARROW_LEFT",
    "arrowright": "ARROW_RIGHT",
    "home": "HOME",
    "end": "END",
    "pageup": "PAGE_UP",
    "pagedown": "PAGE_DOWN",
    "control": "CONTROL",
    "shift": "SHIFT",
    "alt": "ALT",
    "meta": "META",
}


def key_chord(key: str) -> list[str]:
    """``"Control+A"`` -> the Selenium keys to press together, as Playwright names them."""
    from selenium.webdriver.common.keys import Keys

    pressed: list[str] = []
    for part in key.split("+") if len(key) > 1 else [key]:
        name = _KEYS.get(part.lower())
        pressed.append(getattr(Keys, name) if name else part)
    return pressed


def _wanted(expected: Matcher, actual: str, *, contains: bool) -> bool:
    if isinstance(expected, re.Pattern):
        return expected.search(actual) is not None
    got = " ".join(actual.split())
    want = " ".join(expected.split())
    return want in got if contains else got == want


def _dom(element: WebElement, name: str) -> str | None:
    """An attribute as written in the page. Selenium types it as str, but it is None when absent."""
    value: Any = element.get_dom_attribute(name)
    return None if value is None else str(value)


def _value(element: WebElement) -> str:
    """What a field holds."""
    value: Any = element.get_property("value")
    return "" if value is None else str(value)


def _checked(element: WebElement) -> bool:
    aria = _dom(element, "aria-checked")
    return aria == "true" if aria is not None else bool(element.is_selected())


class Element:
    """A way to find an element, resolved each time it is used, so it never goes stale.

    Acting on it waits until exactly one element matches and it is visible and
    enabled. ``.first``, ``.last`` and ``.nth(i)`` pick one of several.
    """

    def __init__(
        self,
        ui: SeleniumUI,
        spec: LocatorSpec,
        *,
        parent: Element | None = None,
        index: int | None = None,
    ) -> None:
        self._ui = ui
        self._spec = spec
        self._parent = parent
        self._index = index

    def __repr__(self) -> str:
        return f"<Element {self.describe()}>"

    def describe(self) -> str:
        """What this element is, as it appears in messages."""
        own = self._spec.describe()
        if self._index is not None:
            pick = {0: "first", -1: "last"}.get(self._index, f"number {self._index + 1}")
            own = f"the {pick} {own}"
        return f"{own} inside {self._parent.describe()}" if self._parent else own

    # Finding

    def _matches(self) -> list[WebElement]:
        driver = self._ui.driver
        scopes: Sequence[Any] = self._parent._matches() if self._parent else [driver]
        if not scopes:
            return []
        found: list[WebElement] = []
        if self._spec.kind in ("css", "xpath"):
            from selenium.webdriver.common.by import By

            by = By.CSS_SELECTOR if self._spec.kind == "css" else By.XPATH
            for scope in scopes:
                found.extend(e for e in scope.find_elements(by, self._spec.value) if e not in found)
        else:
            roots = list(scopes) if self._parent else None
            spec = self._spec
            found = list(
                driver.execute_script(_FIND_JS, spec.kind, spec.value, spec.name, spec.exact, roots)
                or []
            )
        if self._index is None:
            return found
        try:
            return [found[self._index]]
        except IndexError:
            return []

    def _wait(
        self,
        ready: Callable[[WebElement], bool],
        doing: str,
        timeout: float | None,
        *,
        deadline: float | None = None,
    ) -> WebElement:
        from selenium.common.exceptions import StaleElementReferenceException

        limit = self._ui.timeout_s if timeout is None else timeout
        deadline = time.monotonic() + limit if deadline is None else deadline
        why = "nothing matched"
        while True:
            try:
                found = self._matches()
                if len(found) > 1:
                    msg = (
                        f"{self.describe()} matched {len(found)} elements, so prodigyqa "
                        f"can't tell which to {doing}. Use .first, .last or .nth(i), or find "
                        "it by something more specific."
                    )
                    raise ElementError(msg)
                if found:
                    element = found[0]
                    if ready(element):
                        return element
                    why = "it wasn't ready"
            except StaleElementReferenceException:
                why = "the page changed while it was being found"
            if time.monotonic() >= deadline:
                msg = f"Couldn't {doing} {self.describe()} within {limit:g} s: {why}."
                raise ElementError(msg)
            time.sleep(_POLL_S)

    def _actionable(self, element: WebElement) -> bool:
        return bool(element.is_displayed() and element.is_enabled())

    @property
    def element(self) -> WebElement:
        """The one Selenium ``WebElement`` this finds, once it is there."""
        return self._wait(lambda _e: True, "find", None)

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
    ) -> Element:
        """Find an element inside this one, the same way :meth:`SeleniumUI.find` does."""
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
        return Element(self._ui, spec, parent=self)

    @property
    def first(self) -> Element:
        """The first of the elements this matches."""
        return Element(self._ui, self._spec, parent=self._parent, index=0)

    @property
    def last(self) -> Element:
        """The last of the elements this matches."""
        return Element(self._ui, self._spec, parent=self._parent, index=-1)

    def nth(self, index: int) -> Element:
        """The element at ``index`` (from 0) of those this matches."""
        return Element(self._ui, self._spec, parent=self._parent, index=index)

    def count(self) -> int:
        """How many elements match right now. Doesn't wait."""
        return len(self._matches())

    def all(self) -> list[Element]:
        """One :class:`Element` for each element that matches right now."""
        return [self.nth(i) for i in range(self.count())]

    # Acting

    def click(self, *, timeout: float | None = None) -> None:
        """Click it, once it is visible and enabled and nothing covers it."""
        from selenium.common.exceptions import ElementClickInterceptedException

        limit = self._ui.timeout_s if timeout is None else timeout
        deadline = time.monotonic() + limit
        while True:
            element = self._wait(self._actionable, "click", limit, deadline=deadline)
            try:
                element.click()
            except ElementClickInterceptedException:
                if time.monotonic() >= deadline:
                    msg = f"Couldn't click {self.describe()}: something else covers it."
                    raise ElementError(msg) from None
                time.sleep(_POLL_S)
            else:
                return

    def dblclick(self, *, timeout: float | None = None) -> None:
        """Double-click it."""
        from selenium.webdriver.common.action_chains import ActionChains

        element = self._wait(self._actionable, "double-click", timeout)
        ActionChains(self._ui.driver).double_click(element).perform()

    def hover(self, *, timeout: float | None = None) -> None:
        """Move the mouse over it."""
        from selenium.webdriver.common.action_chains import ActionChains

        element = self._wait(lambda e: bool(e.is_displayed()), "hover over", timeout)
        ActionChains(self._ui.driver).move_to_element(element).perform()

    def fill(self, value: str, *, timeout: float | None = None) -> None:
        """Replace what's in a text field with ``value``."""
        element = self._wait(self._actionable, "fill", timeout)
        element.clear()
        if value:
            element.send_keys(value)
        else:  # clear() fires no input event, which frameworks listen for
            self._ui.driver.execute_script(
                "arguments[0].dispatchEvent(new Event('input', {bubbles: true}));", element
            )

    def clear(self, *, timeout: float | None = None) -> None:
        """Empty a text field."""
        self.fill("", timeout=timeout)

    def press(self, key: str, *, timeout: float | None = None) -> None:
        """Press a key on it, named as Playwright names them: ``"Enter"``, ``"Control+A"``."""
        from selenium.webdriver.common.keys import Keys

        element = self._wait(self._actionable, "press a key on", timeout)
        keys = key_chord(key)
        element.send_keys(*keys, *([Keys.NULL] if len(keys) > 1 else []))

    def check(self, *, timeout: float | None = None) -> None:
        """Tick a checkbox or pick a radio button, unless it already is."""
        if not self.is_checked():
            self.click(timeout=timeout)

    def uncheck(self, *, timeout: float | None = None) -> None:
        """Untick a checkbox, unless it already is."""
        if self.is_checked():
            self.click(timeout=timeout)

    def select_option(self, value: str | Iterable[str], *, timeout: float | None = None) -> None:
        """Pick options in a ``<select>`` by their value or their visible text."""
        from selenium.common.exceptions import NoSuchElementException
        from selenium.webdriver.support.select import Select

        element = self._wait(self._actionable, "select an option in", timeout)
        select = Select(element)
        for wanted in [value] if isinstance(value, str) else list(value):
            try:
                select.select_by_value(wanted)
            except NoSuchElementException:
                try:
                    select.select_by_visible_text(wanted)
                except NoSuchElementException:
                    msg = f"{self.describe()} has no option {wanted!r}."
                    raise ElementError(msg) from None

    def focus(self, *, timeout: float | None = None) -> None:
        """Give it the keyboard focus."""
        element = self._wait(lambda _e: True, "focus", timeout)
        self._ui.driver.execute_script("arguments[0].focus();", element)

    def scroll_into_view(self, *, timeout: float | None = None) -> None:
        """Scroll until it is on screen."""
        element = self._wait(lambda _e: True, "scroll to", timeout)
        self._ui.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)

    # Reading

    def text_content(self, *, timeout: float | None = None) -> str:
        """All its text, as in the page source, hidden parts included."""
        element = self._wait(lambda _e: True, "read", timeout)
        return str(self._ui.driver.execute_script("return arguments[0].textContent;", element))

    def inner_text(self, *, timeout: float | None = None) -> str:
        """The text as it shows on screen."""
        return str(self._wait(lambda _e: True, "read", timeout).text)

    def input_value(self, *, timeout: float | None = None) -> str:
        """What's in a text field or ``<select>``."""
        return _value(self._wait(lambda _e: True, "read", timeout))

    def get_attribute(self, name: str, *, timeout: float | None = None) -> str | None:
        """An HTML attribute as written in the page, or None when it isn't there."""
        return _dom(self._wait(lambda _e: True, "read", timeout), name)

    def is_visible(self) -> bool:
        """Whether exactly one element matches and it shows. Doesn't wait."""
        found = self._matches()
        return len(found) == 1 and bool(found[0].is_displayed())

    def is_enabled(self) -> bool:
        """Whether it can be used. Waits for it to be there."""
        return bool(self.element.is_enabled())

    def is_checked(self) -> bool:
        """Whether a checkbox, radio button or switch is on. Waits for it to be there."""
        return _checked(self.element)


class Expect:
    """Assertions that wait for the page to catch up: ``ui.expect(el).to_be_visible()``.

    Each waits up to the timeout, then fails with what it found. Every one has
    a ``not_`` form, like ``not_to_be_visible``.
    """

    def __init__(self, element: Element, timeout_s: float, *, negate: bool = False) -> None:
        self._element = element
        self._timeout_s = timeout_s
        self._negate = negate

    def __getattr__(self, name: str) -> Callable[..., None]:
        if name.startswith("not_to_"):
            positive = name.removeprefix("not_")
            if hasattr(Expect, positive):
                flipped = Expect(self._element, self._timeout_s, negate=not self._negate)
                method: Callable[..., None] = getattr(flipped, positive)
                return method
        msg = f"'Expect' has no assertion {name!r}"
        raise AttributeError(msg)

    def _poll(self, what: str, test: Callable[[], tuple[bool, str]], timeout: float | None) -> None:
        from selenium.common.exceptions import StaleElementReferenceException

        limit = self._timeout_s if timeout is None else timeout
        deadline = time.monotonic() + limit
        while True:
            try:
                ok, seen = test()
            except (ElementError, StaleElementReferenceException) as exc:
                ok, seen = False, str(exc)
            if ok != self._negate:
                return
            if time.monotonic() >= deadline:
                verb = "not to" if self._negate else "to"
                msg = f"Expected {self._element.describe()} {verb} {what}, but {seen}"
                msg += f" after {limit:g} s."
                raise AssertionError(msg)
            time.sleep(_POLL_S)

    def _one(self) -> WebElement | None:
        found = self._element._matches()
        if len(found) > 1:
            msg = f"it matched {len(found)} elements; use .first, .last or .nth(i)"
            raise ElementError(msg)
        return found[0] if found else None

    def to_be_visible(self, *, timeout: float | None = None) -> None:
        """It is there and shows."""

        def test() -> tuple[bool, str]:
            element = self._one()
            if element is None:
                return False, "nothing matched"
            shown = bool(element.is_displayed())
            return shown, "it was visible" if shown else "it was hidden"

        self._poll("be visible", test, timeout)

    def to_be_hidden(self, *, timeout: float | None = None) -> None:
        """Nothing matches, or it doesn't show."""

        def test() -> tuple[bool, str]:
            found = self._element._matches()
            shown = [e for e in found if e.is_displayed()]
            return not shown, f"{len(shown)} shown" if shown else "it was hidden"

        self._poll("be hidden", test, timeout)

    def _state(self, what: str, read: Callable[[WebElement], bool], timeout: float | None) -> None:
        def test() -> tuple[bool, str]:
            element = self._one()
            if element is None:
                return False, "nothing matched"
            ok = read(element)
            return ok, "it was" if ok else "it wasn't"

        self._poll(what, test, timeout)

    def to_be_enabled(self, *, timeout: float | None = None) -> None:
        """It can be used."""
        self._state("be enabled", lambda e: bool(e.is_enabled()), timeout)

    def to_be_disabled(self, *, timeout: float | None = None) -> None:
        """It can't be used."""
        self._state("be disabled", lambda e: not e.is_enabled(), timeout)

    def to_be_checked(self, *, timeout: float | None = None) -> None:
        """A checkbox, radio button or switch is on."""
        self._state("be checked", _checked, timeout)

    def _text(
        self,
        what: str,
        read: Callable[[WebElement], str],
        expected: Matcher,
        contains: bool,
        timeout: float | None,
    ) -> None:
        def test() -> tuple[bool, str]:
            element = self._one()
            if element is None:
                return False, "nothing matched"
            actual = read(element)
            return _wanted(expected, actual, contains=contains), f"it was {actual!r}"

        self._poll(f"{what} {expected!r}" if isinstance(expected, str) else what, test, timeout)

    def to_have_text(self, expected: Matcher, *, timeout: float | None = None) -> None:
        """Its text is ``expected``, ignoring extra spaces, or matches a pattern."""
        self._text("have text", lambda e: str(e.text), expected, False, timeout)

    def to_contain_text(self, expected: Matcher, *, timeout: float | None = None) -> None:
        """Its text contains ``expected``, or matches a pattern."""
        self._text("contain text", lambda e: str(e.text), expected, True, timeout)

    def to_have_value(self, expected: Matcher, *, timeout: float | None = None) -> None:
        """A text field or ``<select>`` holds ``expected``."""
        self._text("have value", _value, expected, False, timeout)

    def to_have_attribute(
        self, name: str, expected: Matcher, *, timeout: float | None = None
    ) -> None:
        """An HTML attribute is ``expected``."""
        self._text(f"have {name}", lambda e: _dom(e, name) or "", expected, False, timeout)

    def to_have_count(self, expected: int, *, timeout: float | None = None) -> None:
        """Exactly ``expected`` elements match."""

        def test() -> tuple[bool, str]:
            found = len(self._element._matches())
            return found == expected, f"{found} matched"

        self._poll(f"match {expected} element(s)", test, timeout)


class PageExpect:
    """Assertions on the page itself: ``ui.expect(ui.page).to_have_title("Home")``."""

    def __init__(self, driver: WebDriver, timeout_s: float, *, negate: bool = False) -> None:
        self._driver = driver
        self._timeout_s = timeout_s
        self._negate = negate

    def __getattr__(self, name: str) -> Callable[..., None]:
        if name.startswith("not_to_") and hasattr(PageExpect, name.removeprefix("not_")):
            flipped = PageExpect(self._driver, self._timeout_s, negate=not self._negate)
            method: Callable[..., None] = getattr(flipped, name.removeprefix("not_"))
            return method
        msg = f"'PageExpect' has no assertion {name!r}"
        raise AttributeError(msg)

    def _poll(
        self, what: str, read: Callable[[], str], expected: Matcher, timeout: float | None
    ) -> None:
        limit = self._timeout_s if timeout is None else timeout
        deadline = time.monotonic() + limit
        while True:
            actual = read()
            if _wanted(expected, actual, contains=False) != self._negate:
                return
            if time.monotonic() >= deadline:
                verb = "not to" if self._negate else "to"
                msg = f"Expected the page {verb} have {what} {expected!r}, but it was {actual!r}"
                raise AssertionError(f"{msg} after {limit:g} s.")
            time.sleep(_POLL_S)

    def to_have_title(self, expected: Matcher, *, timeout: float | None = None) -> None:
        """The page's title is ``expected``, or matches a pattern."""
        self._poll("title", lambda: str(self._driver.title), expected, timeout)

    def to_have_url(self, expected: Matcher, *, timeout: float | None = None) -> None:
        """The page's address is ``expected``, or matches a pattern."""
        self._poll("URL", lambda: str(self._driver.current_url), expected, timeout)


class SeleniumUI:
    """The ``ui`` fixture on Selenium: the same calls as on Playwright.

    It adds readable locators (including 1.x dicts and named locators from
    your files), elements that wait until they are ready, waiting assertions
    through :meth:`expect`, and the hook that runs the NFR checks after every
    :meth:`open`.
    """

    def __init__(
        self,
        driver: WebDriver,
        *,
        timeout_s: float = 10.0,
        on_visit: SeleniumVisitHook | None = None,
        locators: Mapping[str, LocatorSpec] | None = None,
        downloads: Path | None = None,
    ) -> None:
        self._driver = driver
        self.timeout_s = timeout_s
        self._on_visit = on_visit
        self._locators: Mapping[str, LocatorSpec] = locators if locators is not None else Locators()
        self._downloads = downloads
        self._network: SeleniumNetwork | None = None

    def __getitem__(self, name: str) -> Element:
        """Find an element by its name in your locator files: ``ui["login.submit"]``."""
        return Element(self, self._locators[name])

    @property
    def locators(self) -> Mapping[str, LocatorSpec]:
        """The named locators loaded from ``locators`` in ``[tool.prodigyqa]``."""
        return self._locators

    @property
    def driver(self) -> WebDriver:
        """The underlying Selenium ``WebDriver``."""
        return self._driver

    @property
    def page(self) -> WebDriver:
        """The same as :attr:`driver`, so ``ui.page`` works on either backend."""
        return self._driver

    @property
    def network(self) -> SeleniumNetwork:
        """The page's network calls, through WebDriver BiDi: watch, wait for or fake them."""
        if self._network is None:
            from prodigyqa.ui.network import SeleniumNetwork

            self._network = SeleniumNetwork(self._driver)
            self._network._start()
        return self._network

    def open(self, url: str) -> None:
        """Go to ``url`` and wait for it to load, then run the NFR checks when they're on."""
        if self._network is None or not self._network._open(url):
            self._driver.get(url)
        if self._on_visit is not None:
            self._on_visit(self._driver)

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
    ) -> Element:
        """Find an element. Give exactly one way to find it, as on Playwright."""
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
        return Element(self, spec)

    def expect(self, target: Element | WebDriver) -> Any:
        """Waiting assertions on an element, or on the page when given ``ui.page``."""
        if isinstance(target, Element):
            return Expect(target, self.timeout_s)
        return PageExpect(target, self.timeout_s)

    def download(self, trigger: Trigger, *, timeout: float | None = None) -> File:
        """Click ``trigger`` (or call it), wait for the file it downloads, and return it.

        Args:
            trigger: The element that starts the download, or a function that does.
            timeout: Seconds to wait for the download to finish (default 30).

        Returns:
            The saved file, ready to check: ``ui.download(link).expect_type("pdf")``.
        """
        from prodigyqa.files import File
        from prodigyqa.ui.downloads import (
            DOWNLOAD_TIMEOUT_S,
            DownloadError,
            folder,
            start,
            wait_for_new,
        )

        limit = DOWNLOAD_TIMEOUT_S if timeout is None else timeout
        driver = self._driver
        if "se:downloadsEnabled" in (driver.capabilities or {}):  # files stay on the Grid

            def on_grid() -> dict[str, int]:
                return dict.fromkeys(driver.get_downloadable_files(), 0)

            before = set(on_grid())
            start(trigger)
            name = wait_for_new(on_grid, before, limit)
            target = folder(self._downloads)
            driver.download_file(name, str(target))
            return File(target / name)
        downloads = self._downloads
        if downloads is None:
            msg = (
                "This browser wasn't started with a download folder. Use the ui fixture, "
                "or start_driver(settings, downloads=path) and SeleniumUI(..., downloads=path)."
            )
            raise DownloadError(msg)

        def on_disk() -> dict[str, int]:
            return {p.name: p.stat().st_size for p in downloads.iterdir() if p.is_file()}

        before = set(on_disk())
        start(trigger)
        return File(downloads / wait_for_new(on_disk, before, limit))
