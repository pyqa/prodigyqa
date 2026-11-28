from __future__ import annotations

import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

from prodigyqa.ui import UI, LocatorFileError, LocatorNotFoundError, Locators, LocatorSpec
from tests.test_ui import FakePage

TOML = """
[login]
email = { label = "Email" }
submit = { role = "button", name = "Sign in", exact = true }
by_id = { by = "ID", value = "email" }
id_only = { value = "email" }
old_style = { locatorvalue = "pass", by = "By.NAME" }
role_by = { by = "role", value = "link", name = "About us" }
short = "css=#cart"

[checkout.payment]
card = { test_id = "card" }
"""


def write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_toml_groups_become_dotted_names(tmp_path: Path) -> None:
    locators = Locators.load(write(tmp_path, "locators.toml", TOML))
    assert sorted(locators) == [
        "checkout.payment.card",
        "login.by_id",
        "login.email",
        "login.id_only",
        "login.old_style",
        "login.role_by",
        "login.short",
        "login.submit",
    ]
    assert locators["login.email"] == LocatorSpec("label", "Email")
    assert locators["login.submit"] == LocatorSpec("role", "button", name="Sign in", exact=True)
    assert locators["login.old_style"] == LocatorSpec("css", '[name="pass"]')
    assert locators["login.role_by"] == LocatorSpec("role", "link", name="About us")
    assert locators["login.short"] == LocatorSpec("css", "#cart")
    assert locators.where("login.email").endswith("locators.toml")


def test_value_without_by_means_id_and_is_reported_as_the_same_element(tmp_path: Path) -> None:
    """Issue 25: {by, value} and {value} alone are one element, not a guess between two."""
    locators = Locators.load(write(tmp_path, "locators.toml", TOML))
    assert (
        locators["login.id_only"] == locators["login.by_id"] == LocatorSpec("css", '[id="email"]')
    )
    assert locators.same_element == [["login.by_id", "login.id_only"]]


def test_same_name_in_two_files_is_an_error_naming_both(tmp_path: Path) -> None:
    first = write(tmp_path, "a.toml", '[login]\nemail = { label = "Email" }\n')
    second = write(tmp_path, "b.json", '{"login": {"email": {"by": "ID", "value": "email"}}}')
    with pytest.raises(
        LocatorFileError, match=r"'login.email' is defined twice: in .*a.toml and in .*b.json"
    ):
        Locators.load(first, second)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("dup.json", '{"email": {"label": "A"}, "email": {"label": "B"}}'),
        ("dup.yaml", "email:\n  label: A\nemail:\n  label: B\n"),
        ("dup.toml", 'email = { label = "A" }\nemail = { label = "B" }\n'),
        ("dup.csv", "name,by,value\nemail,ID,email\nemail,NAME,email\n"),
    ],
)
def test_duplicate_names_in_one_file_fail_in_every_format(
    tmp_path: Path, name: str, text: str
) -> None:
    with pytest.raises(LocatorFileError, match=r"(defined twice|Cannot overwrite)"):
        Locators.load(write(tmp_path, name, text))


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ('{ by = "ID", value = "a", role = "button" }', "mixes by, value with role"),
        ('{ label = "A", css = "#a" }', "exactly one way"),
        ('{ by = "ID" }', "by needs a value"),
        ('{ value = "a", locatorvalue = "b" }', "disagree"),
        ('{ by = "ID", value = "a", name = "x" }', "name only goes with"),
        ('{ by = "By.HOVER", value = "a" }', "Unknown 1.x locator strategy"),
        ('{ label = "A", colour = "red" }', "unknown key"),
        ('"#cart"', "doesn't say how"),
        ("3", "expected a locator"),
    ],
)
def test_mistakes_name_the_entry_and_the_fix(tmp_path: Path, entry: str, message: str) -> None:
    path = write(tmp_path, "bad.toml", f"broken = {entry}\n")
    with pytest.raises(LocatorFileError, match=message) as info:
        Locators.load(path)
    assert "bad.toml: broken" in str(info.value)


def test_yaml_json_csv_and_excel_load_the_same_way(tmp_path: Path) -> None:
    write(tmp_path, "l.yaml", "login:\n  email: {label: Email}\n")
    write(tmp_path, "l.json", '{"cart": {"test_id": "cart"}}')
    write(
        tmp_path,
        "l.csv",
        "﻿Name,By,Value,Accessible_Name,Exact\n"
        "save,role,button,Save,yes\n"
        ",,,,\n"
        "legacy,CLASS_NAME,btn,,\n",
    )
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["name", "by", "value"])
    sheet.append(["search", "placeholder", "Search"])
    sheet.append(["id_only", None, "q"])
    book.save(tmp_path / "l.xlsx")
    locators = Locators.load("l.yaml", "l.json", "l.csv", "l.xlsx", base=tmp_path)
    assert locators["login.email"] == LocatorSpec("label", "Email")
    assert locators["cart"] == LocatorSpec("test_id", "cart")
    assert locators["save"] == LocatorSpec("role", "button", name="Save", exact=True)
    # 1.x matched "NAME" inside "CLASS_NAME" and picked the wrong strategy; 2.0 matches exactly.
    assert locators["legacy"] == LocatorSpec("css", '[class~="btn"]')
    assert locators["search"] == LocatorSpec("placeholder", "Search")
    assert locators["id_only"] == LocatorSpec("css", '[id="q"]')
    assert locators.where("search").endswith("l.xlsx:2")


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("a.txt", "", "must end in"),
        ("bad.csv", "selector,value\n", "first row must name the columns"),
        ("noname.csv", "name,value\n,email\n", "every row needs a name"),
        ("bad.json", "{", "Expecting"),
        ("bad.yaml", "a: [", "expected"),
        ("bad.toml", "a = ", "Invalid"),
        ("list.json", "[]", "top level must be a table"),
        ("dots.json", '{"a.b": {"label": "x"}}', "not a valid name"),
    ],
)
def test_broken_files_say_what_is_wrong(tmp_path: Path, name: str, text: str, message: str) -> None:
    with pytest.raises(LocatorFileError, match=message):
        Locators.load(write(tmp_path, name, text))


def test_missing_file_and_empty_csv(tmp_path: Path) -> None:
    with pytest.raises(LocatorFileError, match="no such locator file"):
        Locators.load(tmp_path / "nope.toml")
    assert len(Locators.load(write(tmp_path, "empty.csv", ""))) == 0


def test_missing_extras_give_the_install_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "yaml", None)
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    with pytest.raises(LocatorFileError, match=r"prodigyqa\[yaml\]"):
        Locators.load(write(tmp_path, "a.yml", "a: {label: A}\n"))
    with pytest.raises(LocatorFileError, match=r"prodigyqa\[excel\]"):
        Locators.load(write(tmp_path, "a.xlsx", ""))


def test_unknown_names_suggest_close_ones(tmp_path: Path) -> None:
    locators = Locators.load(write(tmp_path, "l.toml", TOML))
    with pytest.raises(LocatorNotFoundError, match=r"Did you mean 'login.email'"):
        locators["login.emial"]
    with pytest.raises(LocatorNotFoundError, match="No locator files are loaded"):
        Locators()["anything"]


def test_ui_finds_elements_by_name(tmp_path: Path) -> None:
    page = FakePage()
    ui = UI(page, locators=Locators.load(write(tmp_path, "l.toml", TOML)))  # type: ignore[arg-type]
    ui["login.submit"]
    assert page.calls == [("get_by_role", ("button",), {"name": "Sign in", "exact": True})]
    assert "login.email" in ui.locators
    assert len(UI(page).locators) == 0  # type: ignore[arg-type]
