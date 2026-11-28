"""Locator specs, and the bridge from 1.x dict locators to 2.0 locators.

2.0 prefers what a user sees, in this order: role and accessible name, label,
placeholder, text, then test id. CSS and XPath still work but are the last
resort, because they break when markup changes. This is the order Playwright
recommends, and it doubles as an accessibility check: if you can't find a
button by its role and name, neither can a screen reader.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

Kind = Literal["role", "label", "placeholder", "text", "test_id", "css", "xpath"]


@dataclass(frozen=True, slots=True)
class LocatorSpec:
    """A backend-neutral description of how to find an element."""

    kind: Kind
    value: str
    name: str | None = None
    exact: bool = False

    def describe(self) -> str:
        """Return a short, readable description for messages and reports."""
        if self.kind == "role":
            return f"{self.value} named {self.name!r}" if self.name else self.value
        return f"{self.kind} {self.value!r}"


def _attr(attribute: str, value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'[{attribute}="{escaped}"]'


def from_legacy(locator: Mapping[str, str]) -> LocatorSpec:
    """Convert a 1.x locator dict such as ``{"locatorvalue": "email", "by": "By.ID"}``.

    Raises:
        ValueError: If the dict has no ``locatorvalue`` or uses an unknown ``by``.
    """
    value = locator.get("locatorvalue")
    if not value:
        msg = f"1.x locator needs a 'locatorvalue': {dict(locator)!r}"
        raise ValueError(msg)
    by = str(locator.get("by", "By.ID")).removeprefix("By.").upper()
    match by:
        case "ID":
            return LocatorSpec("css", _attr("id", value))
        case "NAME":
            return LocatorSpec("css", _attr("name", value))
        case "CLASS_NAME":
            return LocatorSpec("css", _attr("class~", value))
        case "CSS_SELECTOR":
            return LocatorSpec("css", value)
        case "XPATH":
            return LocatorSpec("xpath", value)
        case "TAG_NAME":
            return LocatorSpec("css", value)
        case "LINK_TEXT":
            return LocatorSpec("role", "link", name=value, exact=True)
        case "PARTIAL_LINK_TEXT":
            return LocatorSpec("role", "link", name=value)
        case _:
            msg = (
                f"Unknown 1.x locator strategy {locator.get('by')!r}. Use one of By.ID, "
                "By.NAME, By.CLASS_NAME, By.CSS_SELECTOR, By.XPATH, By.TAG_NAME, "
                "By.LINK_TEXT or By.PARTIAL_LINK_TEXT, or switch to ui.find(role=...)."
            )
            raise ValueError(msg)


def build_spec(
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
) -> LocatorSpec:
    """Turn the keyword arguments of ``ui.find`` into exactly one spec.

    ``target`` may be a 1.x dict, or a string, which is treated as text to
    find. ``name`` only goes with ``role``.

    Raises:
        ValueError: If no way, or more than one way, to find the element is given.
    """
    if name is not None and role is None:
        msg = "name= goes with role=, for example ui.find(role='button', name='Save')"
        raise ValueError(msg)
    given: list[LocatorSpec] = []
    if isinstance(target, Mapping):
        given.append(from_legacy(target))
    elif target is not None:
        given.append(LocatorSpec("text", target, exact=exact))
    if role is not None:
        given.append(LocatorSpec("role", role, name=name, exact=exact))
    for kind, value in (
        ("label", label),
        ("placeholder", placeholder),
        ("text", text),
        ("test_id", test_id),
        ("css", css),
        ("xpath", xpath),
    ):
        if value is not None:
            given.append(LocatorSpec(kind, value, exact=exact))  # type: ignore[arg-type]
    if len(given) != 1:
        msg = (
            "Give exactly one way to find the element, for example "
            "ui.find(role='button', name='Sign in') or ui.find(label='Email'). "
            f"Got {len(given)}."
        )
        raise ValueError(msg)
    return given[0]
