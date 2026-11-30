"""The Selenium backend, driven by fake WebDriver objects. Browser tests are in tests/browser."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    StaleElementReferenceException,
    WebDriverException,
)

from prodigyqa.config import ConfigError, SeleniumConfig, load_config
from prodigyqa.nfr import probe as probe_module
from prodigyqa.nfr.probe import (
    BiDiUnavailableError,
    SeleniumProbe,
    bidi_headers,
    bidi_resource_type,
)
from prodigyqa.results import Status
from prodigyqa.ui import LocatorSpec
from prodigyqa.ui import selenium as backend
from prodigyqa.ui.selenium import (
    Element,
    ElementError,
    SeleniumUI,
    key_chord,
    start_driver,
)


class FakeElement:
    def __init__(
        self,
        text: str = "",
        *,
        displayed: bool = True,
        enabled: bool = True,
        selected: bool = False,
        attrs: dict[str, str] | None = None,
        value: str | None = "",
        tag: str = "div",
    ) -> None:
        self.text = text
        self.displayed = displayed
        self.enabled = enabled
        self.selected = selected
        self.attrs = attrs or {}
        self.value = value
        self.tag_name = tag
        self.clicks = 0
        self.keys: list[str] = []
        self.cleared = 0
        self.intercepted = 0
        self.children: list[FakeElement] = []

    def is_displayed(self) -> bool:
        return self.displayed

    def is_enabled(self) -> bool:
        return self.enabled

    def is_selected(self) -> bool:
        return self.selected

    def get_dom_attribute(self, name: str) -> str | None:
        return self.attrs.get(name)

    def get_property(self, name: str) -> Any:
        return self.value if name == "value" else None

    def click(self) -> None:
        if self.intercepted:
            self.intercepted -= 1
            raise ElementClickInterceptedException("covered")
        self.clicks += 1
        self.selected = not self.selected

    def clear(self) -> None:
        self.cleared += 1
        self.value = ""

    def send_keys(self, *keys: str) -> None:
        self.keys.extend(keys)

    def find_elements(self, _by: str, _value: str) -> list[FakeElement]:
        return list(self.children)


class FakeDriver:
    def __init__(self, found: list[FakeElement] | None = None) -> None:
        self.found = found if found is not None else []
        self.scripts: list[tuple[str, tuple[Any, ...]]] = []
        self.css: list[FakeElement] = []
        self.title = "Home"
        self.current_url = "https://shop.example/"
        self.visited: list[str] = []
        self.quit_called = False

    def execute_script(self, script: str, *args: Any) -> Any:
        self.scripts.append((script, args))
        if script is backend._FIND_JS:
            return self.found() if callable(self.found) else list(self.found)
        if "textContent" in script:
            return args[0].text
        return None

    def find_elements(self, _by: str, _value: str) -> list[FakeElement]:
        return list(self.css)

    def get(self, url: str) -> None:
        self.visited.append(url)
        self.current_url = url

    def quit(self) -> None:
        self.quit_called = True


def raw(element: Element) -> Any:
    """The WebElement an Element finds, typed loosely so it can be compared with a fake."""
    return element.element


def make_ui(found: Any = None, timeout: float = 0.2) -> tuple[SeleniumUI, Any]:
    driver = FakeDriver(found)
    return SeleniumUI(driver, timeout_s=timeout), driver  # type: ignore[arg-type]


# Finding


def test_find_passes_the_locator_to_the_page_script() -> None:
    button = FakeElement("Save")
    ui, driver = make_ui([button])
    element = ui.find(role="button", name="Save", exact=True)
    assert raw(element) is button
    script, args = driver.scripts[-1]
    assert script is backend._FIND_JS
    assert args == ("role", "button", "Save", True, None)


def test_more_than_one_match_names_first_last_and_nth() -> None:
    ui, _ = make_ui([FakeElement("a"), FakeElement("b")])
    with pytest.raises(ElementError, match=r"matched 2 elements.*\.first, \.last or \.nth"):
        ui.find(text="Item").click()


def test_first_last_and_nth_pick_one() -> None:
    items = [FakeElement("a"), FakeElement("b"), FakeElement("c")]
    ui, _ = make_ui(items)
    found = ui.find(text="Item")
    assert raw(found.first) is items[0]
    assert raw(found.last) is items[2]
    assert raw(found.nth(1)) is items[1]
    assert found.count() == 3
    assert [e.element for e in found.all()] == items
    assert found.nth(5).count() == 0
    assert "the last" in found.last.describe()
    assert "number 2" in found.nth(1).describe()
    assert repr(found.first).startswith("<Element the first text")


def test_waiting_gives_up_with_what_it_tried() -> None:
    ui, _ = make_ui([])
    with pytest.raises(ElementError, match=r"Couldn't click text 'Gone' within 0.2 s: nothing"):
        ui.find(text="Gone").click()


def test_waits_for_the_element_to_appear() -> None:
    late = FakeElement("Ready")
    calls = {"n": 0}

    def found() -> list[FakeElement]:
        calls["n"] += 1
        return [late] if calls["n"] > 2 else []

    ui, _ = make_ui(found, timeout=2)
    ui.find(text="Ready").click()
    assert late.clicks == 1


def test_a_stale_element_is_found_again() -> None:
    fresh = FakeElement("x")
    calls = {"n": 0}

    def found() -> list[FakeElement]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise StaleElementReferenceException("gone")
        return [fresh]

    ui, _ = make_ui(found, timeout=2)
    assert raw(ui.find(text="x")) is fresh


def test_hidden_or_disabled_elements_are_not_clicked() -> None:
    ui, _ = make_ui([FakeElement("Pay", enabled=False)])
    with pytest.raises(ElementError, match="it wasn't ready"):
        ui.find(text="Pay").click()


def test_css_and_xpath_use_find_elements() -> None:
    first = FakeElement("x")
    ui, driver = make_ui()
    driver.css = [first, first]
    assert ui.find(css=".x").count() == 1  # the same element twice counts once
    assert raw(ui.find(xpath="//x")) is first


def test_finding_inside_an_element_searches_only_there() -> None:
    row = FakeElement("row")
    cell = FakeElement("cell")
    row.children = [cell]
    ui, driver = make_ui([row])
    assert raw(ui.find(test_id="row").find(css="td")) is cell
    driver.found = [cell]
    inner = ui.find(css=".row")
    driver.css = [row]
    assert raw(inner.find(text="cell")) is cell
    assert driver.scripts[-1][1][-1] == [row]
    assert "inside" in inner.find(text="cell").describe()


def test_nothing_is_found_inside_an_element_that_is_not_there() -> None:
    ui, _ = make_ui([])
    assert ui.find(test_id="missing").find(text="x").count() == 0


def test_named_locators_and_1x_dicts() -> None:
    target = FakeElement("x")
    driver = FakeDriver()
    driver.css = [target]
    spec = LocatorSpec("css", "#login")
    ui = SeleniumUI(driver, locators={"login.submit": spec})  # type: ignore[arg-type]
    assert raw(ui["login.submit"]) is target
    assert ui.locators["login.submit"] == spec
    assert raw(ui.find({"locatorvalue": "email", "by": "By.ID"})) is target


# Acting


def test_click_waits_out_something_covering_it() -> None:
    button = FakeElement("Save")
    button.intercepted = 2
    ui, _ = make_ui([button], timeout=2)
    ui.find(text="Save").click()
    assert button.clicks == 1


def test_click_fails_when_it_stays_covered() -> None:
    button = FakeElement("Save")
    button.intercepted = 1000
    ui, _ = make_ui([button])
    with pytest.raises(ElementError, match="something else covers it"):
        ui.find(text="Save").click()


def test_fill_replaces_the_value_and_clear_empties_it() -> None:
    field_ = FakeElement(value="old")
    ui, driver = make_ui([field_])
    ui.find(label="Email").fill("me@example.com")
    assert field_.cleared == 1
    assert field_.keys == ["me@example.com"]
    ui.find(label="Email").clear()
    assert field_.cleared == 2
    assert "dispatchEvent" in driver.scripts[-1][0]


def test_press_maps_playwright_key_names() -> None:
    from selenium.webdriver.common.keys import Keys

    box = FakeElement()
    ui, _ = make_ui([box])
    ui.find(placeholder="Search").press("Enter")
    ui.find(placeholder="Search").press("Control+a")
    assert box.keys == [Keys.ENTER, Keys.CONTROL, "a", Keys.NULL]
    assert key_chord("+") == ["+"]
    assert key_chord("Shift+ArrowDown") == [Keys.SHIFT, Keys.ARROW_DOWN]


def test_check_and_uncheck_only_click_when_needed() -> None:
    box = FakeElement(selected=False)
    ui, _ = make_ui([box])
    found = ui.find(role="checkbox", name="Terms")
    found.check()
    found.check()
    assert box.clicks == 1
    found.uncheck()
    assert box.clicks == 2
    switch = FakeElement(attrs={"aria-checked": "true"})
    ui2, _ = make_ui([switch])
    assert ui2.find(role="switch").is_checked()


def test_select_option_by_value_then_text(monkeypatch: pytest.MonkeyPatch) -> None:
    picked: list[str] = []

    class FakeSelect:
        def __init__(self, _element: Any) -> None:
            pass

        def select_by_value(self, value: str) -> None:
            if value != "nl":
                raise NoSuchElementException(value)
            picked.append(f"value:{value}")

        def select_by_visible_text(self, text: str) -> None:
            if text == "Mars":
                raise NoSuchElementException(text)
            picked.append(f"text:{text}")

    import selenium.webdriver.support.select as select_module

    monkeypatch.setattr(select_module, "Select", FakeSelect)
    ui, _ = make_ui([FakeElement(tag="select")])
    ui.find(label="Country").select_option("nl")
    ui.find(label="Country").select_option(["Belgium"])
    assert picked == ["value:nl", "text:Belgium"]
    with pytest.raises(ElementError, match="has no option 'Mars'"):
        ui.find(label="Country").select_option("Mars")


def test_hover_and_double_click_use_action_chains(monkeypatch: pytest.MonkeyPatch) -> None:
    done: list[str] = []

    class FakeChain:
        def __init__(self, _driver: Any) -> None:
            pass

        def double_click(self, _el: Any) -> FakeChain:
            done.append("double")
            return self

        def move_to_element(self, _el: Any) -> FakeChain:
            done.append("move")
            return self

        def perform(self) -> None:
            done.append("perform")

    import selenium.webdriver.common.action_chains as chains

    monkeypatch.setattr(chains, "ActionChains", FakeChain)
    ui, _ = make_ui([FakeElement()])
    ui.find(text="Menu").hover()
    ui.find(text="Menu").dblclick()
    assert done == ["move", "perform", "double", "perform"]


def test_focus_and_scroll_run_a_script() -> None:
    ui, driver = make_ui([FakeElement()])
    ui.find(text="x").focus()
    assert "focus()" in driver.scripts[-1][0]
    ui.find(text="x").scroll_into_view()
    assert "scrollIntoView" in driver.scripts[-1][0]


# Reading


def test_reading_an_element() -> None:
    el = FakeElement("Hello  world", value="42", attrs={"href": "/a"})
    ui, _ = make_ui([el])
    found = ui.find(text="Hello")
    assert found.text_content() == "Hello  world"
    assert found.inner_text() == "Hello  world"
    assert found.input_value() == "42"
    assert found.get_attribute("href") == "/a"
    assert found.get_attribute("title") is None
    assert found.is_visible()
    assert found.is_enabled()
    el.value = None
    assert found.input_value() == ""


def test_is_visible_does_not_wait() -> None:
    ui, _ = make_ui([], timeout=60)
    assert not ui.find(text="x").is_visible()


# Expect


def test_expect_passes_once_the_page_catches_up() -> None:
    el = FakeElement("Saving…", displayed=False)
    calls = {"n": 0}

    def found() -> list[FakeElement]:
        calls["n"] += 1
        if calls["n"] > 2:
            el.displayed = True
            el.text = "Saved"
        return [el]

    ui, _ = make_ui(found, timeout=2)
    ui.expect(ui.find(test_id="status")).to_be_visible()
    ui.expect(ui.find(test_id="status")).to_have_text("Saved")
    ui.expect(ui.find(test_id="status")).to_contain_text("ave")
    ui.expect(ui.find(test_id="status")).to_have_text(re.compile(r"^Sav"))


def test_expect_failures_say_what_was_seen() -> None:
    el = FakeElement("Draft", displayed=False, enabled=False, value="a")
    ui, _ = make_ui([el])
    expect = ui.expect(ui.find(test_id="status"))
    with pytest.raises(AssertionError, match=r"to be visible, but it was hidden after 0.2 s"):
        expect.to_be_visible()
    with pytest.raises(AssertionError, match=r"have text 'Saved', but it was 'Draft'"):
        expect.to_have_text("Saved")
    with pytest.raises(AssertionError, match="to be enabled, but it wasn't"):
        expect.to_be_enabled()
    with pytest.raises(AssertionError, match="be checked"):
        expect.to_be_checked()
    with pytest.raises(AssertionError, match="have value 'b'"):
        expect.to_have_value("b")
    with pytest.raises(AssertionError, match="have href"):
        expect.to_have_attribute("href", "/x")
    expect.to_be_hidden()
    expect.to_be_disabled()
    expect.to_have_value("a")


def test_expect_not_forms() -> None:
    el = FakeElement("Saved")
    ui, _ = make_ui([el])
    expect = ui.expect(ui.find(test_id="status"))
    expect.not_to_be_hidden()
    expect.not_to_have_text("Draft")
    expect.not_to_be_checked()
    with pytest.raises(AssertionError, match="not to be visible"):
        expect.not_to_be_visible()
    with pytest.raises(AttributeError, match="no assertion 'not_to_fly'"):
        _ = expect.not_to_fly
    with pytest.raises(AttributeError, match="no assertion 'to_fly'"):
        _ = expect.to_fly


def test_expect_count_and_nothing_found() -> None:
    ui, _ = make_ui([FakeElement(), FakeElement()])
    ui.expect(ui.find(text="x")).to_have_count(2)
    with pytest.raises(AssertionError, match=r"match 3 element.*2 matched"):
        ui.expect(ui.find(text="x")).to_have_count(3, timeout=0)
    with pytest.raises(AssertionError, match="matched 2 elements"):
        ui.expect(ui.find(text="x")).to_be_visible(timeout=0)
    with pytest.raises(AssertionError, match="2 shown"):
        ui.expect(ui.find(text="x")).to_be_hidden(timeout=0)
    empty, _ = make_ui([])
    for assertion in ("to_be_visible", "to_be_enabled", "to_have_text"):
        args = ("x",) if assertion == "to_have_text" else ()
        with pytest.raises(AssertionError, match="nothing matched"):
            getattr(empty.expect(empty.find(text="x")), assertion)(*args, timeout=0)


def test_page_expectations() -> None:
    ui, driver = make_ui()
    ui.expect(ui.page).to_have_title("Home")
    ui.expect(ui.page).to_have_url(re.compile("shop"))
    ui.expect(ui.page).not_to_have_title("Cart")
    with pytest.raises(AssertionError, match="have title 'Cart', but it was 'Home'"):
        ui.expect(ui.page).to_have_title("Cart")
    with pytest.raises(AttributeError):
        _ = ui.expect(driver).not_to_fly


# The page


def test_open_loads_the_page_and_runs_the_visit_hook() -> None:
    seen: list[Any] = []
    driver: Any = FakeDriver()
    ui = SeleniumUI(driver, on_visit=seen.append)
    ui.open("https://shop.example/cart")
    assert driver.visited == ["https://shop.example/cart"]
    assert seen == [driver]
    assert ui.driver is driver
    assert ui.page is driver


# Starting the browser


@dataclass
class Started:
    kind: str
    options: Any
    executor: str = ""


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Started]:
    from selenium import webdriver

    log: list[Started] = []

    def local(kind: str) -> Any:
        def start(*, options: Any) -> str:
            log.append(Started(kind, options))
            return kind

        return start

    for kind in ("Chrome", "Firefox", "Edge"):
        monkeypatch.setattr(webdriver, kind, local(kind))

    def remote(*, command_executor: str, options: Any) -> str:
        log.append(Started("Remote", options, command_executor))
        return "remote"

    monkeypatch.setattr(webdriver, "Remote", remote)
    return log


def test_start_driver_turns_on_bidi_for_each_browser(started: list[Started]) -> None:
    start_driver(SeleniumConfig())
    start_driver(SeleniumConfig(browser="firefox"))
    start_driver(SeleniumConfig(browser="edge", headless=False))
    assert [s.kind for s in started] == ["Chrome", "Firefox", "Edge"]
    assert all(s.options.enable_bidi for s in started)
    assert "--headless=new" in started[0].options.arguments
    assert "-headless" in started[1].options.arguments
    assert started[2].options.arguments == []


def test_start_driver_on_a_grid_reads_secrets_from_the_environment(
    started: list[Started], monkeypatch: pytest.MonkeyPatch
) -> None:
    value = "from-the-environment"
    monkeypatch.setenv("GRID_KEY", value)
    start_driver(SeleniumConfig(remote_url="https://me:${GRID_KEY}@grid.example/wd/hub"))
    assert started[0].executor == f"https://me:{value}@grid.example/wd/hub"
    monkeypatch.delenv("GRID_KEY")
    with pytest.raises(ElementError, match=r"uses \$\{GRID_KEY\}, which your environment"):
        start_driver(SeleniumConfig(remote_url="https://${GRID_KEY}@grid.example"))


# Config


def write_config(tmp_path: Path, body: str) -> Path:
    (tmp_path / "pyproject.toml").write_text(f"[tool.prodigyqa]\n{body}\n", "utf-8")
    return tmp_path


def test_config_reads_the_backend_and_selenium_settings(tmp_path: Path) -> None:
    config = load_config(
        write_config(
            tmp_path,
            'backend = "selenium"\n[tool.prodigyqa.selenium]\nbrowser = "firefox"\n'
            'headless = false\nremote_url = "http://grid:4444"\ntimeout_s = 5',
        )
    )
    assert config.backend == "selenium"
    assert config.selenium == SeleniumConfig("firefox", False, "http://grid:4444", 5.0)
    assert load_config(write_config(tmp_path, "")).backend == "playwright"


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ('backend = "cypress"', "backend must be one of playwright, selenium"),
        ("selenium = 3", "selenium must be a table"),
        ("[tool.prodigyqa.selenium]\ngrid = 1", "unknown selenium key"),
        ('[tool.prodigyqa.selenium]\nbrowser = "safari"', "selenium.browser must be one of"),
        ('[tool.prodigyqa.selenium]\nheadless = "yes"', "selenium.headless must be true"),
        ("[tool.prodigyqa.selenium]\nremote_url = 4444", "selenium.remote_url must be a URL"),
        ("[tool.prodigyqa.selenium]\ntimeout_s = -1", "selenium.timeout_s must be a number"),
    ],
)
def test_config_mistakes(tmp_path: Path, body: str, error: str) -> None:
    with pytest.raises(ConfigError, match=re.escape(error)):
        load_config(write_config(tmp_path, body))


# The page probe


@dataclass
class Registry:
    handlers: dict[str, Any] = field(default_factory=dict)

    def add_event_handler(self, event: str, callback: Any) -> int:
        self.handlers[event] = callback
        return len(self.handlers)

    def add_console_message_handler(self, callback: Any) -> int:
        self.handlers["console"] = callback
        return 1

    def add_javascript_error_handler(self, callback: Any) -> int:
        self.handlers["error"] = callback
        return 2


@dataclass
class ConsoleEntry:
    level: str
    text: str


class ProbedDriver:
    current_window_handle = "top"

    def __init__(self, axe: Any = None) -> None:
        self.network = Registry()
        self.script = Registry()
        self.current_url = "https://shop.example/cart?token=secret"
        self.axe = axe
        self.scripts: list[str] = []

    def execute_script(self, script: str, *_args: Any) -> Any:
        self.scripts.append(script)
        if "largest-contentful-paint" in script:
            return {"ttfb_ms": 120, "load_ms": 900}
        if script.startswith("return axe.run"):
            if isinstance(self.axe, Exception):
                raise self.axe
            return self.axe
        return None

    def get_cookies(self) -> list[dict[str, Any]]:
        return [{"name": "sid", "secure": False, "httpOnly": True, "sameSite": "None"}]


def header(name: str, value: str) -> dict[str, Any]:
    return {"name": name, "value": {"type": "string", "value": value}}


def navigation(url: str) -> dict[str, Any]:
    return {
        "context": "top",
        "navigation": "nav-1",
        "request": {"url": url, "destination": "document", "initiatorType": None, "headers": []},
    }


def test_probe_turns_bidi_events_into_a_page_visit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe_module, "_axe_script", lambda: "/* axe */")
    axe = {
        "violations": [{"id": "image-alt", "impact": "critical", "nodes": [{"target": ["img"]}]}],
        "passes": [{"id": "label"}],
        "testEngine": {"version": "4.11"},
    }
    driver = ProbedDriver(axe)
    probe = SeleniumProbe(driver)
    net = driver.network.handlers
    net["before_request_sent"](navigation("https://old.example/"))
    net["before_request_sent"](navigation("https://shop.example/cart?token=secret"))
    net["response_completed"](
        {
            **navigation("https://shop.example/cart"),
            "response": {
                "url": "https://shop.example/cart",
                "status": 200,
                "headers": [
                    header("Strict-Transport-Security", "max-age=1"),
                    header("traceresponse", "00-a-b-01"),
                ],
            },
        }
    )
    api = {
        "url": "https://api.shop.example/items",
        "initiatorType": "fetch",
        "destination": "",
        "headers": [header("traceparent", "00-a-b-01")],
    }
    net["before_request_sent"]({"context": "top", "navigation": None, "request": api})
    net["response_completed"](
        {
            "context": "top",
            "navigation": None,
            "request": api,
            "response": {"status": 500, "headers": [header("x-request-id", "r1")]},
        }
    )
    net["before_request_sent"](
        {
            "context": "top",
            "navigation": None,
            "request": {"url": "http://cdn.example/a.js", "destination": "script"},
        }
    )
    net["fetch_error"](
        {
            "context": "top",
            "errorText": "net::ERR_NAME_NOT_RESOLVED",
            "request": {"url": "https://gone.example/x.css", "destination": "style"},
        }
    )
    net["before_request_sent"](
        {
            "context": "top",
            "navigation": None,
            "request": {"url": "https://api.openai.com/v1/responses", "initiatorType": "fetch"},
        }
    )
    driver.script.handlers["console"](ConsoleEntry("error", "Boom"))
    driver.script.handlers["console"](ConsoleEntry("info", "hi"))
    driver.script.handlers["error"]({"text": "TypeError: x"})

    visit = probe.collect()
    assert visit.url == "https://shop.example/cart"  # the query, which can hold tokens, is dropped
    assert visit.status == 200
    assert visit.headers == {"strict-transport-security": "max-age=1"}
    assert visit.request_ids == ["traceresponse"]
    assert visit.timings == {"ttfb_ms": 120.0, "load_ms": 900.0}
    assert [c.name for c in visit.cookies] == ["sid"]
    assert visit.console_errors == ["Boom"]
    assert visit.page_errors == ["TypeError: x"]
    assert (visit.api_calls, visit.traced_calls, visit.identified_calls) == (1, 1, 1)
    assert visit.ai_calls == {"api.openai.com": 1}
    kinds = sorted(i.kind for i in visit.request_issues)
    assert kinds == ["failed", "http-error", "mixed-content"]
    assert visit.axe is not None
    assert visit.axe["violations"][0]["id"] == "image-alt"
    assert driver.scripts.index("/* axe */") > 0  # axe runs after the timings


def test_probe_reports_axe_errors_and_can_skip_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe_module, "_axe_script", lambda: "/* axe */")
    visit = SeleniumProbe(ProbedDriver(RuntimeError("CSP"))).collect()
    assert visit.axe is None
    assert visit.axe_error is not None
    assert "CSP" in visit.axe_error
    empty = SeleniumProbe(ProbedDriver(None)).collect()
    assert empty.axe_error == "axe-core ran but returned no result on this page."
    quiet = SeleniumProbe(ProbedDriver(), accessibility=False).collect()
    assert (quiet.axe, quiet.axe_error) == (None, None)
    monkeypatch.setattr(probe_module, "_axe_script", lambda: None)
    assert SeleniumProbe(ProbedDriver()).collect().axe is None


def test_probe_needs_bidi() -> None:
    class Classic:
        current_window_handle = "top"

        @property
        def network(self) -> Any:
            raise AttributeError("no BiDi")

    with pytest.raises(BiDiUnavailableError, match="need WebDriver BiDi"):
        SeleniumProbe(Classic())


def test_bidi_helpers() -> None:
    from selenium.webdriver.common.bidi.network import Header

    assert bidi_headers([Header("X-A", {"type": "string", "value": "1"}), {"name": "b"}]) == {
        "x-a": "1",
        "b": "",
    }
    assert bidi_headers(None) == {}
    assert bidi_resource_type({"initiatorType": "xmlhttprequest"}) == "xhr"
    assert bidi_resource_type({"destination": "image"}) == "image"
    assert bidi_resource_type({}) == "other"


# The ui fixture

FAKE_BROWSER = """
import pytest

from prodigyqa.ui import selenium as backend


class Driver:
    current_window_handle = "top"
    current_url = "https://shop.example/"
    title = "Shop"

    def __init__(self, settings):
        self.settings = settings
        self.quit_called = False

    def get(self, url):
        self.current_url = url

    def execute_script(self, script, *args):
        return {} if "largest-contentful-paint" in script else None

    def get_cookies(self):
        return []

    def quit(self):
        STARTED.append("quit")


class Registry:
    def add_event_handler(self, event, callback):
        return 1

    def add_console_message_handler(self, callback):
        return 1

    def add_javascript_error_handler(self, callback):
        return 1


class BiDiDriver(Driver):
    network = Registry()
    script = Registry()


STARTED = []


@pytest.fixture(autouse=True)
def fake_browser(monkeypatch, request):
    kind = BiDiDriver if request.config.getoption("--bidi", default=True) else Driver

    def start(settings, downloads=None):
        STARTED.append(settings.browser)
        return kind(settings)

    monkeypatch.setattr(backend, "start_driver", start)
"""


def test_the_ui_fixture_runs_on_selenium_when_the_config_says_so(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyprojecttoml(
        '[tool.prodigyqa]\nbackend = "selenium"\n'
        '[tool.prodigyqa.selenium]\nbrowser = "firefox"\ntimeout_s = 3\n'
    )
    pytester.makeconftest(FAKE_BROWSER)
    pytester.makepyfile(
        """
        from prodigyqa.ui.selenium import SeleniumUI
        from conftest import STARTED

        def test_shop(ui):
            assert isinstance(ui, SeleniumUI)
            assert ui.timeout_s == 3
            ui.open("https://shop.example/cart")
            assert ui.driver.current_url == "https://shop.example/cart"
            assert STARTED == ["firefox"]
        """
    )
    pytester.runpytest().assert_outcomes(passed=1)


def test_the_backend_option_wins_and_nfr_checks_run_on_selenium(
    pytester: pytest.Pytester,
) -> None:
    pytester.makeconftest(FAKE_BROWSER)
    pytester.makepyfile(
        """
        def test_shop(ui):
            ui.open("https://shop.example/")
        """
    )
    pytester.runpytest("--qa-backend=selenium", "--qa-nfr", "--qa-report=out").assert_outcomes(
        passed=1
    )
    data = json.loads((pytester.path / "out" / "results.json").read_text("utf-8"))
    names = {c["name"] for c in data["checks"]}
    assert {"performance", "security", "reliability"} <= names


def test_nfr_checks_on_selenium_without_bidi_fail_with_how_to_fix(
    pytester: pytest.Pytester,
) -> None:
    pytester.makeconftest(
        FAKE_BROWSER
        + '\n\ndef pytest_addoption(parser):\n    parser.addoption("--bidi", default=False)\n'
    )
    pytester.makepyfile("def test_shop(ui):\n    pass\n")
    result = pytester.runpytest("--qa-backend=selenium", "--qa-nfr")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*need WebDriver BiDi*"])


def test_a_bad_backend_in_the_ini_is_a_usage_error(pytester: pytest.Pytester) -> None:
    pytester.makeini("[pytest]\nqa_backend = cypress\n")
    pytester.makepyfile("def test_shop(ui):\n    pass\n")
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(["*qa_backend must be one of playwright, selenium*"])


# prodigyqa check URL on Selenium


class URLDriver(ProbedDriver):
    def __init__(self, fail: set[str] | None = None) -> None:
        super().__init__({"violations": [], "passes": []})
        self.fail = fail or set()
        self.cleared = 0
        self.quit_called = False
        self.load_timeout = 0.0

    def set_page_load_timeout(self, seconds: float) -> None:
        self.load_timeout = seconds

    def get(self, url: str) -> None:
        from selenium.common.exceptions import TimeoutException

        if url in self.fail:
            raise TimeoutException("Timed out receiving message from renderer\nstack")
        self.current_url = url
        self.network.handlers["before_request_sent"](navigation(url))
        self.network.handlers["response_completed"](
            {**navigation(url), "response": {"url": url, "status": 200, "headers": []}}
        )

    def execute_script(self, script: str, *args: Any) -> Any:
        if "querySelectorAll('a[href]" in script:
            return {"links": ["https://shop.example/about"], "text": "Hello", "lang": "en"}
        return super().execute_script(script, *args)

    def delete_all_cookies(self) -> None:
        self.cleared += 1

    def quit(self) -> None:
        self.quit_called = True


def test_check_urls_loads_pages_with_selenium(monkeypatch: pytest.MonkeyPatch) -> None:
    from prodigyqa.nfr.browse import check_urls

    driver = URLDriver(fail={"https://down.example/"})
    monkeypatch.setattr(backend, "start_driver", lambda _settings: driver)
    results = check_urls(
        ["https://shop.example/", "https://down.example/"],
        selenium=SeleniumConfig(),
        timeout_s=12,
    )
    assert driver.load_timeout == 12
    assert driver.quit_called
    assert driver.cleared == 1
    failed = [r for r in results if r.name == "page loads"]
    assert failed[0].message == "Timed out receiving message from renderer"
    assert {r.target for r in results if r.name == "security"} == {"https://shop.example/"}


def test_check_urls_crawls_with_selenium(monkeypatch: pytest.MonkeyPatch) -> None:
    from prodigyqa.config import CrawlConfig
    from prodigyqa.nfr.browse import check_urls

    driver = URLDriver()
    monkeypatch.setattr(backend, "start_driver", lambda _settings: driver)
    results = check_urls(
        ["https://shop.example/"],
        selenium=SeleniumConfig(),
        crawl=CrawlConfig(enabled=True, max_pages=2, external=False),
    )
    pages = {r.target for r in results if r.name == "security"}
    assert pages == {"https://shop.example/", "https://shop.example/about"}
    links = next(r for r in results if r.name == "broken-links")
    assert links.metrics["checked"] == 1.0  # the visited page's own status; nothing fetched


def test_check_urls_explains_when_selenium_cannot_start(monkeypatch: pytest.MonkeyPatch) -> None:
    from selenium.common.exceptions import SessionNotCreatedException

    from prodigyqa.nfr.browse import BrowserUnavailableError, check_urls

    def broken(_settings: SeleniumConfig) -> Any:
        raise SessionNotCreatedException("This version of ChromeDriver only supports 130\nmore")

    monkeypatch.setattr(backend, "start_driver", broken)
    with pytest.raises(BrowserUnavailableError, match=r"couldn't start chrome: .*supports 130$"):
        check_urls(["https://shop.example/"], selenium=SeleniumConfig())

    class Classic(URLDriver):
        @property
        def network(self) -> Any:
            raise AttributeError("no BiDi")

        @network.setter
        def network(self, _value: Any) -> None:
            pass

    classic = Classic()
    monkeypatch.setattr(backend, "start_driver", lambda _settings: classic)
    with pytest.raises(BrowserUnavailableError, match="need WebDriver BiDi"):
        check_urls(["https://shop.example/"], selenium=SeleniumConfig())
    assert classic.quit_called


class ShotDriver(URLDriver):
    def execute_script(self, script: str, *args: Any) -> Any:
        if "devicePixelRatio" in script:
            return [[0, 0, 2, 2]]
        return super().execute_script(script, *args)

    def get_screenshot_as_png(self) -> bytes:
        import io

        from PIL import Image

        out = io.BytesIO()
        Image.new("RGB", (4, 4), (255, 255, 255)).save(out, format="PNG")
        return out.getvalue()


def test_check_urls_takes_a_screenshot_of_each_page_with_selenium(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from prodigyqa.config import VisualConfig
    from prodigyqa.nfr.browse import check_urls
    from prodigyqa.visual import PageShots

    monkeypatch.setattr(backend, "start_driver", lambda _settings: ShotDriver())
    shots = PageShots(VisualConfig(), tmp_path, update=True)
    results = check_urls(["https://shop.example/"], selenium=SeleniumConfig(), shots=shots)
    visual = [r for r in results if r.name == "visual"]
    assert [v.status for v in visual] == [Status.PASSED]
    assert (tmp_path / "prodigyqa-baselines" / "shop.example.png").is_file()

    class Broken(ShotDriver):
        def get_screenshot_as_png(self) -> bytes:
            raise WebDriverException("no such window")

    monkeypatch.setattr(backend, "start_driver", lambda _settings: Broken())
    results = check_urls(["https://shop.example/"], selenium=SeleniumConfig(), shots=shots)
    assert next(r for r in results if r.name == "visual").status is Status.ERRORED


def test_check_urls_runs_in_a_thread_of_its_own_inside_an_asyncio_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import threading

    from prodigyqa.nfr.browse import check_urls

    driver = URLDriver()
    started_in: list[threading.Thread] = []

    def start(_settings: SeleniumConfig) -> URLDriver:
        started_in.append(threading.current_thread())
        return driver

    monkeypatch.setattr(backend, "start_driver", start)

    async def inside_a_loop() -> list[str]:
        return [r.name for r in check_urls(["https://shop.example/"], selenium=SeleniumConfig())]

    assert "security" in asyncio.run(inside_a_loop())
    assert started_in[0] is not threading.main_thread()
    assert driver.quit_called


def test_start_driver_saves_downloads_in_the_folder_it_is_given(
    started: list[Started], tmp_path: Path
) -> None:
    start_driver(SeleniumConfig(), downloads=tmp_path / "local")
    prefs = started[0].options.experimental_options["prefs"]
    assert prefs["download.default_directory"] == str(tmp_path / "local")
    assert (tmp_path / "local").is_dir()
    start_driver(SeleniumConfig(remote_url="https://grid.example/wd/hub"), downloads=tmp_path / "g")
    assert started[1].options.enable_downloads is True
    assert not (tmp_path / "g").exists()  # the Grid keeps them until ui.download() asks
