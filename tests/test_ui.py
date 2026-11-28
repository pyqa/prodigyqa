from typing import Any

import pytest

from prodigyqa.ui import UI, LocatorSpec, resolve


class FakePage:
    """Records calls the way a Playwright Page would receive them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, method: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> str:
            self.calls.append((method, args, kwargs))
            return f"<{method}>"

        return record


@pytest.mark.parametrize(
    ("spec", "call"),
    [
        (
            LocatorSpec("role", "button", name="Save"),
            ("get_by_role", ("button",), {"name": "Save", "exact": False}),
        ),
        (LocatorSpec("label", "Email"), ("get_by_label", ("Email",), {"exact": False})),
        (
            LocatorSpec("placeholder", "Search"),
            ("get_by_placeholder", ("Search",), {"exact": False}),
        ),
        (LocatorSpec("text", "Hi", exact=True), ("get_by_text", ("Hi",), {"exact": True})),
        (LocatorSpec("test_id", "cart"), ("get_by_test_id", ("cart",), {})),
        (LocatorSpec("css", "#a"), ("locator", ("css=#a",), {})),
        (LocatorSpec("xpath", "//a"), ("locator", ("xpath=//a",), {})),
    ],
)
def test_resolve_maps_specs_to_playwright(
    spec: LocatorSpec, call: tuple[str, tuple[Any, ...], dict[str, Any]]
) -> None:
    page = FakePage()
    resolve(page, spec)  # type: ignore[arg-type]
    assert page.calls == [call]


def test_open_calls_the_visit_hook() -> None:
    page = FakePage()
    seen: list[Any] = []
    ui = UI(page, on_visit=lambda p, r: seen.append((p, r)))  # type: ignore[arg-type]
    response = ui.open("https://example.com")
    assert page.calls[0] == ("goto", ("https://example.com",), {"wait_until": "load"})
    assert seen == [(page, response)]
    assert ui.page is page  # type: ignore[comparison-overlap]


def test_find_accepts_legacy_dicts() -> None:
    page = FakePage()
    UI(page).find({"locatorvalue": "email", "by": "By.ID"})  # type: ignore[arg-type]
    assert page.calls == [("locator", ('css=[id="email"]',), {})]


def test_ui_fixture_explains_how_to_install_the_extra(pytester: pytest.Pytester) -> None:
    # A None entry in sys.modules makes the import fail; pytester restores it after.
    pytester.makeconftest("import sys\nsys.modules['pytest_playwright'] = None\n")
    pytester.makepyfile("def test_page(ui): pass")
    result = pytester.runpytest()
    result.assert_outcomes(errors=1)
    result.stdout.re_match_lines([r".*pip install 'prodigyqa\[ui\]'"])
    result.stdout.no_fnmatch_line("*During handling*")
