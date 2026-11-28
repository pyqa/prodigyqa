import pytest

from prodigyqa.ui.locators import LocatorSpec, build_spec, from_legacy


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        ({"locatorvalue": "email", "by": "By.ID"}, LocatorSpec("css", '[id="email"]')),
        ({"locatorvalue": "q", "by": "By.NAME"}, LocatorSpec("css", '[name="q"]')),
        ({"locatorvalue": "btn", "by": "By.CLASS_NAME"}, LocatorSpec("css", '[class~="btn"]')),
        ({"locatorvalue": "#a > b", "by": "By.CSS_SELECTOR"}, LocatorSpec("css", "#a > b")),
        ({"locatorvalue": "//div", "by": "By.XPATH"}, LocatorSpec("xpath", "//div")),
        ({"locatorvalue": "h1", "by": "By.TAG_NAME"}, LocatorSpec("css", "h1")),
        (
            {"locatorvalue": "Home", "by": "By.LINK_TEXT"},
            LocatorSpec("role", "link", name="Home", exact=True),
        ),
        (
            {"locatorvalue": "Ho", "by": "By.PARTIAL_LINK_TEXT"},
            LocatorSpec("role", "link", name="Ho"),
        ),
        ({"locatorvalue": "email"}, LocatorSpec("css", '[id="email"]')),
    ],
)
def test_legacy_locators_convert(legacy: dict[str, str], expected: LocatorSpec) -> None:
    assert from_legacy(legacy) == expected


def test_legacy_id_with_quotes_is_escaped() -> None:
    assert from_legacy({"locatorvalue": 'a"b', "by": "By.ID"}).value == '[id="a\\"b"]'


def test_legacy_errors_are_actionable() -> None:
    with pytest.raises(ValueError, match="locatorvalue"):
        from_legacy({"by": "By.ID"})
    with pytest.raises(ValueError, match=r"ui\.find\(role="):
        from_legacy({"locatorvalue": "x", "by": "By.SHADOW"})


def test_build_spec_prefers_one_strategy() -> None:
    assert build_spec(role="button", name="Save") == LocatorSpec("role", "button", name="Save")
    assert build_spec("Welcome") == LocatorSpec("text", "Welcome")
    assert build_spec(label="Email", exact=True) == LocatorSpec("label", "Email", exact=True)
    assert build_spec({"locatorvalue": "x", "by": "By.ID"}).kind == "css"


def test_build_spec_rejects_ambiguity() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        build_spec()
    with pytest.raises(ValueError, match="exactly one"):
        build_spec(label="Email", text="Email")
    with pytest.raises(ValueError, match="name= goes with role="):
        build_spec(name="Save")


def test_describe() -> None:
    assert LocatorSpec("role", "button", name="Save").describe() == "button named 'Save'"
    assert LocatorSpec("role", "main").describe() == "main"
    assert LocatorSpec("css", "#a").describe() == "css '#a'"
