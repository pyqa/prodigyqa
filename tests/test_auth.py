"""Signing in once per run, and two-step codes. Browser runs are in tests/browser."""

from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import prodigyqa.ui.selenium  # noqa: F401 - loaded here, so nested runs patch the same module
from prodigyqa import auth
from prodigyqa.auth import (
    SignInError,
    SignIns,
    TOTPError,
    registered,
    restore_selenium_state,
    selenium_state,
    sign_in,
    sign_in_for,
    totp,
    totp_code,
)

# The RFC 6238 test keys, in base32 as a site shows them
SHA1_SECRET = base64.b32encode(b"1234567890" * 2).decode()
SHA256_SECRET = base64.b32encode(b"1234567890" * 3 + b"12").decode()
SHA512_SECRET = base64.b32encode(b"1234567890" * 6 + b"1234").decode()


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no sign-ins and no used codes."""
    monkeypatch.setattr(auth, "_SIGN_INS", {})
    monkeypatch.setattr(auth, "_used", {})


def link(secret: str, **extra: str) -> str:
    query = "&".join(f"{k}={v}" for k, v in {"secret": secret, **extra}.items())
    return f"otpauth://totp/Shop:admin%40shop.example?{query}&issuer=Shop"


# Two-step codes


@pytest.mark.parametrize(
    ("at", "sha1", "sha256", "sha512"),
    [
        (59, "94287082", "46119246", "90693936"),
        (1111111109, "07081804", "68084774", "25091201"),
        (1234567890, "89005924", "91819424", "93441116"),
        (20000000000, "65353130", "77737706", "47863826"),
    ],
)
def test_codes_match_the_rfc_6238_examples(at: int, sha1: str, sha256: str, sha512: str) -> None:
    assert totp_code(link(SHA1_SECRET, digits="8"), at=at) == sha1
    assert totp_code(link(SHA256_SECRET, digits="8", algorithm="SHA256"), at=at) == sha256
    assert totp_code(link(SHA512_SECRET, digits="8", algorithm="SHA512"), at=at) == sha512


def test_a_plain_secret_gives_six_digits_and_forgives_spaces_and_case() -> None:
    assert totp_code(SHA1_SECRET, at=59) == "287082"
    spaced = " ".join(SHA1_SECRET[i : i + 4] for i in range(0, len(SHA1_SECRET), 4)).lower()
    assert totp_code(spaced, at=59) == "287082"
    assert totp_code(link(SHA1_SECRET, period="60"), at=59) == totp_code(SHA1_SECRET, at=0)


@pytest.mark.parametrize(
    ("secret", "message"),
    [
        ("not base32!", "isn't a valid two-step secret"),
        ("", "isn't a valid two-step secret"),
        ("otpauth://hotp/Shop?secret=" + SHA1_SECRET, "only time-based"),
        (link(SHA1_SECRET, algorithm="MD5"), "SHA1, SHA256 or SHA512"),
        (link(SHA1_SECRET, digits="4"), "6 to 10 digits"),
        (link(SHA1_SECRET, period="soon"), "whole numbers"),
    ],
)
def test_a_bad_secret_says_what_is_wrong_without_showing_it(secret: str, message: str) -> None:
    with pytest.raises(TOTPError, match=message) as caught:
        totp_code(secret, at=0)
    assert SHA1_SECRET not in str(caught.value)


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock(10.0)
    monkeypatch.setattr(auth, "_clock", clock)
    monkeypatch.setattr(auth, "_sleep", clock.sleep)
    return clock


def test_totp_reads_the_secret_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    monkeypatch.setenv("ADMIN_TOTP_SECRET", SHA1_SECRET)
    assert totp("ADMIN_TOTP_SECRET") == totp_code(SHA1_SECRET, at=10)
    assert clock.slept == []


def test_totp_waits_for_a_fresh_code_near_the_end_of_its_window(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    monkeypatch.setenv("ADMIN_TOTP_SECRET", link(SHA1_SECRET))
    clock.now = 58.5
    code = totp("ADMIN_TOTP_SECRET")
    assert clock.slept == [pytest.approx(1.55)]
    assert code == totp_code(SHA1_SECRET, at=60)


def test_totp_never_gives_the_same_code_twice(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    monkeypatch.setenv("ADMIN_TOTP_SECRET", SHA1_SECRET)
    first = totp("ADMIN_TOTP_SECRET")
    second = totp("ADMIN_TOTP_SECRET")
    assert clock.slept == [pytest.approx(20.05)]
    assert first == totp_code(SHA1_SECRET, at=10)
    assert second == totp_code(SHA1_SECRET, at=30)


@pytest.mark.parametrize(
    ("argument", "message"),
    [
        ("ADMIN_TOTP_SECRET", "ADMIN_TOTP_SECRET isn't set"),
        (SHA1_SECRET, "takes the name of an environment variable"),
        ("otpauth://totp/x?secret=" + SHA1_SECRET, "takes the name of an environment variable"),
        ("my secret", "needs an environment variable's name"),
    ],
)
def test_totp_explains_a_missing_or_misplaced_secret(
    monkeypatch: pytest.MonkeyPatch, argument: str, message: str
) -> None:
    monkeypatch.delenv("ADMIN_TOTP_SECRET", raising=False)
    with pytest.raises(TOTPError, match=message) as caught:
        totp(argument)
    assert SHA1_SECRET not in str(caught.value)


def test_totp_names_the_variable_when_its_secret_is_bad(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_TOTP_SECRET", "nope!")
    with pytest.raises(TOTPError, match="ADMIN_TOTP_SECRET isn't a valid"):
        totp("ADMIN_TOTP_SECRET")


# Registering sign-ins


def test_sign_in_registers_by_name_or_by_the_function_name() -> None:
    @sign_in("admin")
    def as_admin(ui: Any) -> None: ...

    @sign_in
    def shopper(ui: Any) -> None: ...

    assert registered() == {"admin": as_admin, "shopper": shopper}
    assert sign_in_for("admin") is as_admin


def test_registering_the_same_function_again_is_fine() -> None:
    def admin(ui: Any) -> None: ...

    sign_in(admin)
    sign_in(admin)
    assert sign_in_for("admin") is admin


def test_two_different_sign_ins_with_one_name_are_an_error() -> None:
    @sign_in("admin")
    def first(ui: Any) -> None: ...

    def second(ui: Any) -> None: ...

    with pytest.raises(SignInError, match=r"Two sign-ins are called 'admin'.*Rename one"):
        sign_in("admin")(second)


def test_a_bad_account_name_is_an_error() -> None:
    with pytest.raises(SignInError, match="letters, digits"):
        sign_in("admin user")


def test_an_unknown_account_lists_the_known_ones_and_how_to_add_one() -> None:
    with pytest.raises(SignInError, match=r"No sign-in for 'admin' \(registered: none yet\)"):
        sign_in_for("admin")

    @sign_in
    def shopper(ui: Any) -> None: ...

    with pytest.raises(SignInError, match=r"(?s)registered: shopper\).*@sign_in\('admin'\)"):
        sign_in_for("admin")


# Saved sessions

STATE = {"cookies": [{"name": "sid", "value": "abc"}], "origins": []}


def test_the_first_caller_signs_in_and_everyone_else_reads_the_file(tmp_path: Path) -> None:
    calls = []

    def make() -> dict[str, Any]:
        calls.append(1)
        return STATE

    folder = tmp_path / "signed-in"
    assert SignIns(folder).state("admin", make) == STATE
    assert SignIns(folder).state("admin", make) == STATE  # another worker
    assert len(calls) == 1
    saved = folder / "admin.json"
    assert json.loads(saved.read_text("utf-8")) == STATE
    if os.name != "nt":  # Windows has no owner-only file modes
        assert stat.S_IMODE(saved.stat().st_mode) == 0o600
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert not (folder / "admin.lock").exists()


def test_a_process_keeps_the_session_it_has_read(tmp_path: Path) -> None:
    sign_ins = SignIns(tmp_path)
    sign_ins.state("admin", lambda: STATE)
    (tmp_path / "admin.json").unlink()
    assert sign_ins.state("admin", lambda: {}) == STATE


def test_a_failed_sign_in_fails_everyone_else_fast(tmp_path: Path) -> None:
    def broken() -> dict[str, Any]:
        msg = "Wrong password\nmore detail"
        raise AssertionError(msg)

    with pytest.raises(AssertionError, match="Wrong password"):
        SignIns(tmp_path).state("admin", broken)
    with pytest.raises(SignInError, match="failed earlier in this run: AssertionError: Wrong"):
        SignIns(tmp_path).state("admin", lambda: STATE)
    assert not (tmp_path / "admin.lock").exists()


def test_a_failure_with_no_message_still_says_what_failed(tmp_path: Path) -> None:
    def broken() -> dict[str, Any]:
        raise TimeoutError

    with pytest.raises(TimeoutError):
        SignIns(tmp_path).state("admin", broken)
    assert (tmp_path / "admin.error").read_text("utf-8") == "TimeoutError: no message"


def test_waiting_for_another_worker_that_is_signing_in(tmp_path: Path) -> None:
    (tmp_path / "admin.lock").touch()
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds
        if now[0] > 1:  # the other worker finishes
            (tmp_path / "admin.json").write_text(json.dumps(STATE), "utf-8")

    sign_ins = SignIns(tmp_path, clock=lambda: now[0], sleep=sleep)
    assert sign_ins.state("admin", lambda: pytest.fail("should not sign in")) == STATE


def test_giving_up_on_a_worker_that_never_finishes(tmp_path: Path) -> None:
    (tmp_path / "admin.lock").touch()
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    sign_ins = SignIns(tmp_path, timeout=2, clock=lambda: now[0], sleep=sleep)
    with pytest.raises(SignInError, match=r"Waited 2s .* delete .*admin\.lock"):
        sign_ins.state("admin", lambda: STATE)


# Selenium sessions, through fake BiDi objects


class Storage:
    def __init__(self, cookies: list[Any]) -> None:
        self.cookies = cookies
        self.set: list[dict[str, Any]] = []

    def get_cookies(self) -> Any:
        return SimpleNamespace(cookies=self.cookies)

    def set_cookie(self, cookie: dict[str, Any]) -> None:
        self.set.append(cookie)


class Driver:
    def __init__(self, cookies: list[Any] | None = None, items: Any = None) -> None:
        self.storage = Storage(cookies or [])
        self.items = items
        self.visited: list[str] = []
        self.scripts: list[tuple[str, tuple[Any, ...]]] = []

    def execute_script(self, script: str, *args: Any) -> Any:
        self.scripts.append((script, args))
        if script == "return location.origin":
            return "https://shop.example"
        if "Object.entries" in script:
            return self.items
        return None

    def get(self, url: str) -> None:
        self.visited.append(url)


def cookie(name: str, value: Any, **extra: Any) -> Any:
    fields = {
        "domain": ".shop.example",
        "path": "/",
        "http_only": True,
        "secure": True,
        "same_site": "strict",
        "expiry": None,
    }
    return SimpleNamespace(name=name, value=value, **{**fields, **extra})


def test_selenium_state_saves_cookies_and_local_storage_as_playwright_does() -> None:
    driver = Driver(
        cookies=[
            cookie("sid", SimpleNamespace(type="string", value="abc"), expiry=1900000000),
            cookie("plain", "x", same_site=None, path=None, http_only=None, secure=None),
            cookie("blob", SimpleNamespace(type="base64", value="AAEC")),
            cookie("empty", None, same_site="none"),
        ],
        items=[["token", "t-1"]],
    )
    state = selenium_state(driver)
    assert state["cookies"] == [
        {
            "name": "sid",
            "value": "abc",
            "domain": ".shop.example",
            "path": "/",
            "expires": 1900000000.0,
            "httpOnly": True,
            "secure": True,
            "sameSite": "Strict",
        },
        {
            "name": "plain",
            "value": "x",
            "domain": ".shop.example",
            "path": "/",
            "expires": -1,
            "httpOnly": False,
            "secure": False,
            "sameSite": "Lax",
        },
        {
            "name": "empty",
            "value": "",
            "domain": ".shop.example",
            "path": "/",
            "expires": -1,
            "httpOnly": True,
            "secure": True,
            "sameSite": "None",
        },
    ]
    assert state["origins"] == [
        {"origin": "https://shop.example", "localStorage": [{"name": "token", "value": "t-1"}]}
    ]


def test_selenium_state_skips_empty_local_storage() -> None:
    assert selenium_state(Driver(items=None))["origins"] == []


def test_restoring_puts_back_cookies_and_local_storage() -> None:
    driver = Driver()
    restore_selenium_state(
        driver,
        {
            "cookies": [
                {"name": "sid", "value": "abc", "domain": ".shop.example", "expires": 19e8},
                {"name": "theme", "value": "dark", "domain": "shop.example", "sameSite": "None"},
            ],
            "origins": [
                {"origin": "https://shop.example", "localStorage": [{"name": "t", "value": "1"}]},
                {"origin": "https://empty.example", "localStorage": []},
            ],
        },
    )
    assert driver.storage.set == [
        {
            "name": "sid",
            "value": {"type": "string", "value": "abc"},
            "domain": ".shop.example",
            "path": "/",
            "httpOnly": False,
            "secure": False,
            "sameSite": "lax",
            "expiry": 1900000000,
        },
        {
            "name": "theme",
            "value": {"type": "string", "value": "dark"},
            "domain": "shop.example",
            "path": "/",
            "httpOnly": False,
            "secure": False,
            "sameSite": "none",
        },
    ]
    assert driver.visited == ["https://shop.example", "about:blank"]
    assert driver.scripts[-1][1] == ([["t", "1"]],)


def test_restoring_only_cookies_stays_on_the_page() -> None:
    driver = Driver()
    restore_selenium_state(driver, {"cookies": [], "origins": []})
    assert driver.visited == []


def test_selenium_without_bidi_says_how_to_fix_it() -> None:
    with pytest.raises(SignInError, match="needs WebDriver BiDi"):
        selenium_state(SimpleNamespace())
    with pytest.raises(SignInError, match="needs WebDriver BiDi"):
        restore_selenium_state(
            SimpleNamespace(), {"cookies": [{"name": "a", "value": "b", "domain": "x"}]}
        )


def test_playwright_state_signs_in_on_its_own_context_and_closes_it() -> None:
    seen: list[Any] = []

    class Context:
        closed = False

        def new_page(self) -> str:
            return "page"

        def storage_state(self, *, indexed_db: bool) -> dict[str, Any]:
            assert indexed_db
            return STATE

        def close(self) -> None:
            self.closed = True

    context = Context()

    @sign_in("admin")
    def admin(ui: Any) -> None:
        seen.append(ui)

    assert auth.playwright_state(lambda: context, "admin", lambda page: ("ui", page)) == STATE
    assert seen == [("ui", "page")]
    assert context.closed


# The signed_in marker on the ui fixture

FAKE_SELENIUM = """
from types import SimpleNamespace

import pytest

from prodigyqa.auth import sign_in
from prodigyqa.ui import selenium as backend

DRIVERS = []
SIGNED_IN = []


class Storage:
    def __init__(self):
        self.set = []

    def get_cookies(self):
        value = SimpleNamespace(type="string", value="abc")
        sid = SimpleNamespace(name="sid", value=value, domain="shop.example", path="/",
                              http_only=True, secure=True, same_site="lax", expiry=None)
        return SimpleNamespace(cookies=[sid])

    def set_cookie(self, cookie):
        self.set.append(cookie)


class Driver:
    current_url = "about:blank"

    def __init__(self):
        self.storage = Storage()
        DRIVERS.append(self)

    def get(self, url):
        self.current_url = url

    def execute_script(self, script, *args):
        return "https://shop.example" if "origin" in script else None

    def quit(self):
        pass


@pytest.fixture(autouse=True)
def fake_browser(monkeypatch):
    monkeypatch.setattr(backend, "start_driver", lambda settings, downloads=None: Driver())


@pytest.fixture
def seen():
    return SimpleNamespace(drivers=DRIVERS, signed_in=SIGNED_IN)


@sign_in("admin")
def admin(ui):
    ui.open("https://shop.example/login")
    SIGNED_IN.append(ui.driver)
"""


def test_selenium_tests_sign_in_once_and_reuse_the_session(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(FAKE_SELENIUM)
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.signed_in("admin")
        def test_first(ui, seen):
            assert seen.signed_in == [ui.driver]
            assert ui.driver.current_url == "about:blank"

        @pytest.mark.signed_in(account="admin")
        def test_second(ui, seen):
            assert len(seen.signed_in) == 1
            assert ui.driver is seen.drivers[1]
            assert [c["name"] for c in ui.driver.storage.set] == ["sid"]

        def test_not_signed_in(ui):
            assert ui.driver.storage.set == []
        """
    )
    pytester.runpytest("--qa-backend=selenium").assert_outcomes(passed=3)
    assert not list(pytester.path.rglob("prodigyqa-signed-in"))


def test_an_unknown_account_fails_with_how_to_add_it(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(FAKE_SELENIUM)
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.signed_in("shopper")
        def test_cart(ui):
            pass
        """
    )
    result = pytester.runpytest("--qa-backend=selenium")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*No sign-in for 'shopper' (registered: admin)*"])


def test_the_marker_takes_one_account_name(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(FAKE_SELENIUM)
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.signed_in("admin", "shopper")
        def test_cart(ui):
            pass
        """
    )
    result = pytester.runpytest("--qa-backend=selenium")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*signed_in takes one account name*"])


def test_a_failed_sign_in_fails_the_rest_fast(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(
        FAKE_SELENIUM
        + "\n\n@sign_in\ndef broken(ui):\n    raise AssertionError('Wrong password')\n"
    )
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.signed_in("broken")
        def test_one(ui):
            pass

        @pytest.mark.signed_in("broken")
        def test_two(ui):
            pass
        """
    )
    result = pytester.runpytest("--qa-backend=selenium")
    result.assert_outcomes(errors=2)
    result.stdout.fnmatch_lines(
        ["*Wrong password*", "*failed earlier in this run: AssertionError: Wrong password*"]
    )


FAKE_PLAYWRIGHT = """
import sys
import types

import pytest

# The ui fixture only checks that pytest-playwright is installed; it may not be.
sys.modules.setdefault("pytest_playwright", types.ModuleType("pytest_playwright"))

from prodigyqa.auth import sign_in

CONTEXTS = []


class Page:
    def __init__(self, context):
        self.context = context
        self.url = "about:blank"

    def goto(self, url, wait_until="load"):
        self.url = url


class Context:
    def __init__(self, kwargs):
        self.kwargs = kwargs
        self.closed = False
        CONTEXTS.append(self)

    def new_page(self):
        return Page(self)

    def storage_state(self, indexed_db=False):
        return {"cookies": [{"name": "sid", "value": "abc"}], "origins": [], "idb": indexed_db}

    def close(self):
        self.closed = True


@pytest.fixture
def new_context():
    return lambda **kwargs: Context(kwargs)


@pytest.fixture
def contexts():
    return CONTEXTS


@pytest.fixture
def page():
    pytest.fail("a signed-in test should not use the plain page")


@sign_in("admin")
def admin(ui):
    ui.open("https://shop.example/login")
"""


def test_playwright_tests_start_from_the_saved_session(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(FAKE_PLAYWRIGHT)
    pytester.makepyfile(
        """
        import pytest

        SAVED = {"cookies": [{"name": "sid", "value": "abc"}], "origins": [], "idb": True}

        @pytest.mark.signed_in("admin")
        def test_first(ui, contexts):
            sign_in, mine = contexts
            assert sign_in.closed and sign_in.kwargs == {}
            assert mine.kwargs == {"storage_state": SAVED}
            assert ui.page.context is mine

        @pytest.mark.signed_in("admin")
        def test_second(ui, contexts):
            assert len(contexts) == 3
            assert ui.page.context.kwargs == {"storage_state": SAVED}
        """
    )
    pytester.runpytest().assert_outcomes(passed=2)


def test_playwright_tests_fail_fast_after_a_failed_sign_in(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(
        FAKE_PLAYWRIGHT
        + "\n\n@sign_in\ndef broken(ui):\n    raise AssertionError('No dashboard')\n"
    )
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.signed_in("broken")
        def test_one(ui):
            pass

        @pytest.mark.signed_in("broken")
        def test_two(ui):
            pass
        """
    )
    result = pytester.runpytest("-p", "no:randomly")
    result.assert_outcomes(errors=2)
    result.stdout.fnmatch_lines(["*failed earlier in this run: AssertionError: No dashboard*"])


def test_parallel_workers_share_one_sign_in(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(
        FAKE_SELENIUM
        + """

@sign_in
def counted(ui):
    with open("sign-ins.txt", "a", encoding="utf-8") as out:
        out.write("signed in\\n")
"""
    )
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.parametrize("n", range(8))
        @pytest.mark.signed_in("counted")
        def test_page(ui, n):
            pass
        """
    )
    pytester.runpytest_subprocess("--qa-backend=selenium", "-n", "2").assert_outcomes(passed=8)
    assert (pytester.path / "sign-ins.txt").read_text("utf-8") == "signed in\n"
    assert not list(pytester.path.rglob("prodigyqa-signed-in"))
