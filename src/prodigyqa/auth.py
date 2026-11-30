"""Sign in once per run, and type two-step codes for test accounts.

Write how to sign in once, in ``conftest.py``, and mark the tests that need it:

.. code-block:: python

    # conftest.py
    import os

    from prodigyqa.auth import sign_in, totp


    @sign_in("admin")
    def admin(ui):
        ui.open("https://app.example/login")
        ui.find(label="Email").fill(os.environ["ADMIN_EMAIL"])
        ui.find(label="Password").fill(os.environ["ADMIN_PASSWORD"])
        ui.find(label="Code").fill(totp("ADMIN_TOTP_SECRET"))
        ui.find(role="button", name="Sign in").click()
        ui.expect(ui.find(text="Dashboard")).to_be_visible()


    # test_reports.py
    import pytest


    @pytest.mark.signed_in("admin")
    def test_reports(ui):
        ui.open("https://app.example/reports")  # already signed in

The first test that needs ``admin`` signs in, in a browser of its own, and the
session (cookies, local storage and, on Playwright, IndexedDB) is saved. Every
later test, in every pytest-xdist worker, starts from that saved session, so
the sign-in runs once per run. The saved sessions are deleted when the run ends.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import struct
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar, overload
from urllib.parse import parse_qs, unquote, urlsplit

__all__ = [
    "SignInError",
    "SignIns",
    "TOTPError",
    "registered",
    "sign_in",
    "sign_in_for",
    "totp",
    "totp_code",
]

SignInFunction = Callable[[Any], object]
"""Signs in on the ``ui`` it is given. It should end on a page that proves it worked."""

F = TypeVar("F", bound=SignInFunction)

_ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BASE32 = re.compile(r"[A-Z2-7]{16,}=*")
_ALGORITHMS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}
_SIGN_INS: dict[str, SignInFunction] = {}
_POLL_S = 0.2


class SignInError(RuntimeError):
    """Signing in failed, or the account has no sign-in. The message says how to fix it."""


class TOTPError(ValueError):
    """A two-step secret is missing or isn't valid. The message never shows the secret."""


# Two-step codes


def _secret(value: str, where: str) -> tuple[bytes, int, int, str]:
    """Decode a base32 secret, or an ``otpauth://`` link, into key, digits, period, algorithm."""
    digits, period, algorithm = 6, 30, "SHA1"
    text = value.strip()
    if text.lower().startswith("otpauth://"):
        parts = urlsplit(text)
        if parts.netloc.lower() != "totp":
            msg = f"{where} is an otpauth://{parts.netloc} link; only time-based (totp) codes work."
            raise TOTPError(msg)
        query = {k.lower(): v[0] for k, v in parse_qs(parts.query).items()}
        text = unquote(query.get("secret", ""))
        try:
            digits = int(query.get("digits", "6"))
            period = int(query.get("period", "30"))
        except ValueError:
            msg = f"{where}: digits and period in the otpauth:// link must be whole numbers."
            raise TOTPError(msg) from None
        algorithm = query.get("algorithm", "SHA1").upper()
    if algorithm not in _ALGORITHMS or not 6 <= digits <= 10 or period <= 0:
        msg = f"{where}: use SHA1, SHA256 or SHA512, 6 to 10 digits and a period above 0."
        raise TOTPError(msg)
    cleaned = re.sub(r"[\s-]", "", text).upper()
    try:
        key = base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))
    except binascii.Error:
        key = b""
    if not key:
        msg = (
            f"{where} isn't a valid two-step secret. Use the base32 text the site shows "
            "under 'can't scan the code', or the otpauth:// link in the QR code."
        )
        raise TOTPError(msg)
    return key, digits, period, algorithm


def totp_code(secret: str, *, at: float | None = None) -> str:
    """The time-based one-time code (RFC 6238) for ``secret`` at time ``at`` (now by default).

    Args:
        secret: The base32 secret, or an ``otpauth://totp/...`` link with its
            own digits, period and algorithm.
        at: Seconds since the epoch.
    """
    key, digits, period, algorithm = _secret(secret, "The secret")
    counter = int((time.time() if at is None else at) // period)
    mac = hmac.new(key, struct.pack(">Q", counter), _ALGORITHMS[algorithm]).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**digits).zfill(digits)


_used: dict[str, int] = {}
_clock: Callable[[], float] = time.time
_sleep: Callable[[float], None] = time.sleep


def totp(env: str, *, fresh_for: float = 3.0) -> str:
    """The current two-step code for the secret in the environment variable ``env``.

    The secret never goes in your code or config: set it in your environment
    or your CI's secrets, as the base32 text or the ``otpauth://`` link.

    If the code would expire within ``fresh_for`` seconds, it waits for the next
    one, so a code never runs out between typing and submitting. It also never
    gives the same code twice, since many sites refuse a code that was used.

    Args:
        env: The name of the environment variable holding the secret.
        fresh_for: Seconds the code must stay valid for.
    """
    value = os.environ.get(env)
    if not value:
        if _BASE32.fullmatch(env) or "otpauth:" in env.lower():
            msg = (
                "totp() takes the name of an environment variable holding the secret, not "
                "the secret. Put the secret in an environment variable (in CI, a secret) "
                "and pass its name, like totp('ADMIN_TOTP_SECRET')."
            )
        elif not _ENV_NAME.fullmatch(env):
            msg = f"totp() needs an environment variable's name, like 'ADMIN_TOTP_SECRET': {env!r}"
        else:
            msg = (
                f"{env} isn't set. Set it to the test account's two-step secret: the base32 "
                "text, or the otpauth:// link from the QR code. In CI, add it as a secret."
            )
        raise TOTPError(msg)
    _, _, period, _ = _secret(value, env)
    key = hashlib.sha256(value.encode()).hexdigest()
    now = _clock()
    counter = int(now // period)
    left = period - now % period
    if left < fresh_for or _used.get(key) == counter:
        _sleep(left + 0.05)
        now = _clock()
        counter = int(now // period)
    _used[key] = counter
    return totp_code(value, at=now)


# Who signs in, and how


@overload
def sign_in(account: str, /) -> Callable[[F], F]: ...


@overload
def sign_in(account: F, /) -> F: ...


def sign_in(account: str | F, /) -> Callable[[F], F] | F:
    """Register how to sign in as ``account``, for tests marked ``signed_in(account)``.

    Use it on a function that takes ``ui`` and signs in, in ``conftest.py``:
    ``@sign_in("admin")``, or plain ``@sign_in`` to use the function's name.
    """

    def register(function: F) -> F:
        name = account if isinstance(account, str) else function.__name__
        _check_name(name)
        known = _SIGN_INS.get(name)
        if known is not None and _where(known) != _where(function):
            msg = (
                f"Two sign-ins are called {name!r}: {_where(known)} and {_where(function)}. "
                "Rename one."
            )
            raise SignInError(msg)
        _SIGN_INS[name] = function
        return function

    if isinstance(account, str):
        _check_name(account)
        return register
    return register(account)


def _check_name(name: str) -> None:
    if not _ACCOUNT.fullmatch(name):
        msg = (
            f"Can't name a sign-in {name!r}: use letters, digits, '.', '_' or '-', "
            "up to 64 characters."
        )
        raise SignInError(msg)


def _where(function: SignInFunction) -> str:
    code = getattr(function, "__code__", None)
    place = f"{code.co_filename}:{code.co_firstlineno}" if code is not None else "?"
    return f"{getattr(function, '__qualname__', function)!s} ({place})"


def registered() -> dict[str, SignInFunction]:
    """Every sign-in registered so far, by account."""
    return dict(_SIGN_INS)


def sign_in_for(account: str) -> SignInFunction:
    """The sign-in registered for ``account``, or an error that says how to add one."""
    try:
        return _SIGN_INS[account]
    except KeyError:
        known = ", ".join(sorted(_SIGN_INS)) or "none yet"
        msg = (
            f"No sign-in for {account!r} (registered: {known}). Add one in conftest.py:\n"
            f"    @sign_in({account!r})\n"
            "    def sign_in_as(ui): ..."
        )
        raise SignInError(msg) from None


# Saved sessions, shared by every worker of the run


class SignIns:
    """Each account's saved session for this run, made once and shared through files.

    The first process to need an account takes a lock file, signs in and saves
    the session; the others wait for the file. A failed sign-in is saved too,
    so every test that needs that account fails at once with the same reason.

    Args:
        folder: Where the sessions live: one folder for the whole run.
        timeout: Seconds to wait for another worker's sign-in.
    """

    def __init__(
        self,
        folder: Path,
        *,
        timeout: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.folder = folder
        self._timeout = timeout
        self._clock = clock
        self._sleep = sleep
        self._cache: dict[str, dict[str, Any]] = {}

    def state(self, account: str, make: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """The saved session for ``account``, calling ``make`` to sign in if no one has yet."""
        if account in self._cache:
            return self._cache[account]
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        saved = self.folder / f"{account}.json"
        failed = self.folder / f"{account}.error"
        lock = self.folder / f"{account}.lock"
        deadline = self._clock() + self._timeout
        while True:
            if saved.is_file():
                state: dict[str, Any] = json.loads(saved.read_text(encoding="utf-8"))
                self._cache[account] = state
                return state
            if failed.is_file():
                reason = failed.read_text(encoding="utf-8")
                msg = f"Signing in as {account} failed earlier in this run: {reason}"
                raise SignInError(msg)
            try:
                handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                if self._clock() >= deadline:
                    msg = (
                        f"Waited {self._timeout:g}s for another worker to sign in as {account}. "
                        f"If no run is in progress, delete {lock}."
                    )
                    raise SignInError(msg) from None
                self._sleep(_POLL_S)
                continue
            os.close(handle)
            return self._sign_in(account, make, saved, failed, lock)

    def _sign_in(
        self,
        account: str,
        make: Callable[[], dict[str, Any]],
        saved: Path,
        failed: Path,
        lock: Path,
    ) -> dict[str, Any]:
        try:
            state = make()
        except BaseException as exc:
            lines = str(exc).strip().splitlines()
            reason = f"{type(exc).__name__}: {lines[0] if lines else 'no message'}"
            _write(failed, reason)
            raise
        else:
            _write(saved, json.dumps(state))
        finally:
            lock.unlink(missing_ok=True)
        self._cache[account] = state
        return state


def _write(path: Path, text: str) -> None:
    """Write a file only this user can read, all at once, so no reader sees half of it."""
    partial = path.with_name(path.name + ".partial")
    handle = os.open(partial, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        out.write(text)
    os.replace(partial, path)


# Playwright


def playwright_state(new_context: Callable[..., Any], account: str, ui_for: Any) -> dict[str, Any]:
    """Sign in as ``account`` in a new browser context and return its storage state."""
    function = sign_in_for(account)
    context = new_context()
    try:
        function(ui_for(context.new_page()))
        state: dict[str, Any] = context.storage_state(indexed_db=True)
        return state
    finally:
        context.close()


# Selenium, through WebDriver BiDi

_SAME_SITE_OUT = {"strict": "Strict", "lax": "Lax", "none": "None"}
BIDI_HINT = (
    "Signing in once per run on Selenium needs WebDriver BiDi: Selenium 4.54 or later with "
    "Chrome, Edge or Firefox, and on a Selenium Grid, a recent Grid 4 release."
)


def _cookie_out(cookie: Any) -> dict[str, Any] | None:
    value: Any = getattr(cookie, "value", None)
    if hasattr(value, "value"):
        if getattr(value, "type", "string") != "string":
            return None  # binary cookie values can't be carried in the shared format
        value = value.value
    expiry = getattr(cookie, "expiry", None)
    return {
        "name": cookie.name,
        "value": "" if value is None else str(value),
        "domain": cookie.domain,
        "path": cookie.path or "/",
        "expires": float(expiry) if expiry else -1,
        "httpOnly": bool(cookie.http_only),
        "secure": bool(cookie.secure),
        "sameSite": _SAME_SITE_OUT.get(str(cookie.same_site or "").lower(), "Lax"),
    }


def selenium_state(driver: Any) -> dict[str, Any]:
    """The browser's cookies (all sites) and this page's local storage, in Playwright's format."""
    try:
        cookies = driver.storage.get_cookies().cookies
    except Exception as exc:  # every way BiDi can be missing ends here
        raise SignInError(BIDI_HINT) from exc
    origin = driver.execute_script("return location.origin")
    items = driver.execute_script("return Object.entries(window.localStorage || {})") or []
    origins = []
    if items and origin and origin != "null":
        origins.append(
            {"origin": origin, "localStorage": [{"name": k, "value": v} for k, v in items]}
        )
    out = [c for c in (_cookie_out(cookie) for cookie in cookies) if c is not None]
    return {"cookies": out, "origins": origins}


def restore_selenium_state(driver: Any, state: dict[str, Any]) -> None:
    """Put a saved session's cookies and local storage into a fresh Selenium browser."""
    try:
        for cookie in state.get("cookies", []):
            raw: dict[str, Any] = {
                "name": cookie["name"],
                "value": {"type": "string", "value": cookie["value"]},
                "domain": cookie["domain"],
                "path": cookie.get("path", "/"),
                "httpOnly": bool(cookie.get("httpOnly")),
                "secure": bool(cookie.get("secure")),
                "sameSite": str(cookie.get("sameSite", "Lax")).lower(),
            }
            if cookie.get("expires", -1) > 0:
                raw["expiry"] = int(cookie["expires"])
            driver.storage.set_cookie(cookie=raw)
    except AttributeError as exc:
        raise SignInError(BIDI_HINT) from exc
    for origin in state.get("origins", []):
        pairs = [[item["name"], item["value"]] for item in origin.get("localStorage", [])]
        if not pairs:
            continue
        driver.get(origin["origin"])
        driver.execute_script(
            "for (const [k, v] of arguments[0]) window.localStorage.setItem(k, v)", pairs
        )
    if state.get("origins"):
        driver.get("about:blank")
