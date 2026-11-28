"""Locator files: name your elements once, use them by name in every test.

A locator file (an "object repository") keeps selectors out of test code, so a
changed page means one edit. TOML and JSON need nothing extra; YAML needs
``prodigyqa[yaml]`` and Excel needs ``prodigyqa[excel]``.

.. code-block:: toml

    # locators.toml
    [login]
    email = { label = "Email" }
    submit = { role = "button", name = "Sign in" }
    legacy_id = { by = "ID", value = "email" }   # Selenium-style still works

Then ``ui["login.submit"].click()``.

Ambiguity is an error, never a silent pick:

* a name defined twice, in one file or across files, fails at load with both
  places;
* an entry that mixes two ways to find an element (``by``/``value`` and
  ``role``, say) fails, because there is no right one to choose;
* ``value`` without ``by`` means ``by = "ID"``, as it did in 1.x, so
  ``{value = "email"}`` and ``{by = "ID", value = "email"}`` are the same
  element. Different names that find the same element load fine and are listed
  in :attr:`Locators.same_element` so you can merge them.
"""

from __future__ import annotations

import csv
import difflib
import json
import tomllib
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prodigyqa.ui.locators import LocatorSpec, build_spec, from_legacy

STRATEGIES = ("role", "label", "placeholder", "text", "test_id", "css", "xpath")
"""2.0 ways to find an element, in Playwright's recommended order."""

_CLASSIC = ("by", "value", "locatorvalue")
_ENTRY_KEYS = frozenset((*STRATEGIES, *_CLASSIC, "name", "exact"))
_TABLE_COLUMNS = ("name", "by", "value", "accessible_name", "exact")
_SUFFIXES = (".toml", ".json", ".yaml", ".yml", ".csv", ".xlsx")


class LocatorFileError(ValueError):
    """A locator file has a mistake. The message names the file, the entry and the fix."""


class LocatorNotFoundError(KeyError):
    """No locator has that name. The message suggests the closest names."""

    def __str__(self) -> str:
        return str(self.args[0])


@dataclass(frozen=True, slots=True)
class _Entry:
    spec: LocatorSpec
    where: str


def _spec_from_mapping(entry: Mapping[str, Any], where: str) -> LocatorSpec:
    unknown = sorted(set(entry) - _ENTRY_KEYS)
    if unknown:
        msg = (
            f"{where}: unknown key(s) {', '.join(unknown)}. "
            f"Use one of {', '.join(STRATEGIES)}, or by and value."
        )
        raise LocatorFileError(msg)
    exact = bool(entry.get("exact", False))
    classic = [k for k in _CLASSIC if k in entry]
    modern = [k for k in STRATEGIES if k in entry]
    if classic and modern:
        msg = (
            f"{where}: mixes {', '.join(classic)} with {', '.join(modern)}, so there is no "
            "single right element. Keep one way to find it."
        )
        raise LocatorFileError(msg)
    try:
        if not classic:
            return build_spec(
                **{k: str(entry[k]) for k in (*modern, "name") if k in entry}, exact=exact
            )
        value, old = entry.get("value"), entry.get("locatorvalue")
        if value is not None and old is not None and value != old:
            msg = f"{where}: value {value!r} and locatorvalue {old!r} disagree. Keep one."
            raise LocatorFileError(msg)
        value = value if value is not None else old
        if value in (None, ""):
            msg = f"{where}: by needs a value, for example {{ by = 'ID', value = 'email' }}."
            raise LocatorFileError(msg)
        by = str(entry.get("by") or "ID").strip()
        kind = by.lower()
        if kind in STRATEGIES:
            name = entry.get("name")
            return build_spec(
                **{kind: str(value)}, name=str(name) if name is not None else None, exact=exact
            )
        if "name" in entry:
            msg = f"{where}: name only goes with by = 'role'."
            raise LocatorFileError(msg)
        return from_legacy({"locatorvalue": str(value), "by": by})
    except LocatorFileError:
        raise
    except ValueError as exc:
        raise LocatorFileError(f"{where}: {exc}") from exc


def _spec_from_string(value: str, where: str) -> LocatorSpec:
    kind, sep, rest = value.partition("=")
    if sep and kind.strip() in STRATEGIES and kind.strip() != "role":
        return LocatorSpec(kind.strip(), rest.strip())  # type: ignore[arg-type]
    msg = (
        f"{where}: {value!r} doesn't say how to find the element. "
        "Write it as css=..., xpath=..., label=..., text=..., placeholder=... or test_id=..., "
        "or as a table such as { role = 'button', name = 'Save' }."
    )
    raise LocatorFileError(msg)


def _is_entry(value: Mapping[str, Any]) -> bool:
    return bool(set(value) & (_ENTRY_KEYS - {"name", "exact"}))


def _flatten(data: Any, path: Path, prefix: str = "") -> Iterator[tuple[str, LocatorSpec, str]]:
    if not isinstance(data, Mapping):
        msg = f"{path}: the top level must be a table of named locators."
        raise LocatorFileError(msg)
    for key, value in data.items():
        if not isinstance(key, str) or not key or "." in key:
            msg = f"{path}: {prefix}{key!r} is not a valid name (no dots, not empty)."
            raise LocatorFileError(msg)
        name = f"{prefix}{key}"
        where = f"{path}: {name}"
        if isinstance(value, str):
            yield name, _spec_from_string(value, where), str(path)
        elif isinstance(value, Mapping) and _is_entry(value):
            yield name, _spec_from_mapping(value, where), str(path)
        elif isinstance(value, Mapping):
            yield from _flatten(value, path, f"{name}.")
        else:
            msg = f"{where}: expected a locator or a group of locators, got {type(value).__name__}."
            raise LocatorFileError(msg)


def _no_duplicate_keys(path: Path) -> Any:
    def hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        seen: dict[str, Any] = {}
        for key, value in pairs:
            if key in seen:
                msg = f"{path}: {key!r} is defined twice in the same table. Keep one."
                raise LocatorFileError(msg)
            seen[key] = value
        return seen

    return hook


def _load_yaml(path: Path) -> Any:
    try:
        import yaml
    except ImportError as exc:
        msg = f"{path}: YAML locator files need the yaml extra: pip install 'prodigyqa[yaml]'"
        raise LocatorFileError(msg) from exc

    class _StrictLoader(yaml.SafeLoader):
        pass

    def construct_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode) -> dict[Any, Any]:
        loader.flatten_mapping(node)
        result: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node)
            if key in result:
                line = key_node.start_mark.line + 1
                msg = f"{path}:{line}: {key!r} is defined twice in the same table. Keep one."
                raise LocatorFileError(msg)
            result[key] = loader.construct_object(value_node)
        return result

    _StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping)
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=_StrictLoader)  # noqa: S506 - a SafeLoader subclass
    except yaml.YAMLError as exc:
        raise LocatorFileError(f"{path}: {exc}") from exc


def _rows_to_entries(path: Path, rows: list[list[Any]]) -> Iterator[tuple[str, LocatorSpec, str]]:
    if not rows:
        return
    header = [str(c or "").strip().lower() for c in rows[0]]
    missing = [c for c in ("name", "value") if c not in header]
    unknown = [c for c in header if c and c not in _TABLE_COLUMNS]
    if missing or unknown:
        msg = (
            f"{path}: the first row must name the columns {', '.join(_TABLE_COLUMNS)} "
            f"(name and value are required); got {', '.join(h for h in header if h) or 'nothing'}."
        )
        raise LocatorFileError(msg)
    seen: dict[str, int] = {}
    for number, row in enumerate(rows[1:], start=2):
        cells = {
            header[i]: str(v).strip()
            for i, v in enumerate(row)
            if i < len(header) and header[i] and v is not None and str(v).strip()
        }
        if not cells:
            continue
        name = cells.pop("name", "")
        where = f"{path}:{number}: {name or '(no name)'}"
        if not name:
            msg = f"{where}: every row needs a name."
            raise LocatorFileError(msg)
        if name in seen:
            msg = f"{path}: {name!r} is defined twice, on rows {seen[name]} and {number}. Keep one."
            raise LocatorFileError(msg)
        seen[name] = number
        entry: dict[str, Any] = {"value": cells.get("value", "")}
        if "by" in cells:
            entry["by"] = cells["by"]
        if "accessible_name" in cells:
            entry["name"] = cells["accessible_name"]
        if cells.get("exact", "").lower() in {"true", "yes", "1"}:
            entry["exact"] = True
        yield name, _spec_from_mapping(entry, where), f"{path}:{number}"


def _read(path: Path) -> Iterator[tuple[str, LocatorSpec, str]]:
    suffix = path.suffix.lower()
    if suffix not in _SUFFIXES:
        msg = f"{path}: locator files must end in {', '.join(_SUFFIXES)}."
        raise LocatorFileError(msg)
    if not path.is_file():
        msg = f"{path}: no such locator file."
        raise LocatorFileError(msg)
    if suffix == ".toml":
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:  # TOML itself rejects duplicate keys
            raise LocatorFileError(f"{path}: {exc}") from exc
        yield from _flatten(data, path)
    elif suffix == ".json":
        try:
            data = json.loads(
                path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys(path)
            )
        except json.JSONDecodeError as exc:
            raise LocatorFileError(f"{path}: {exc}") from exc
        yield from _flatten(data, path)
    elif suffix in {".yaml", ".yml"}:
        yield from _flatten(_load_yaml(path), path)
    elif suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as handle:
            yield from _rows_to_entries(path, list(csv.reader(handle)))
    else:
        yield from _rows_to_entries(path, _excel_rows(path))


def _excel_rows(path: Path) -> list[list[Any]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        msg = f"{path}: Excel locator files need the excel extra: pip install 'prodigyqa[excel]'"
        raise LocatorFileError(msg) from exc
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        return [list(row) for row in sheet.iter_rows(values_only=True)]
    finally:
        workbook.close()


@dataclass(frozen=True)
class Locators(Mapping[str, LocatorSpec]):
    """Named locators loaded from one or more files.

    Example:
        .. code-block:: python

            locators = Locators.load("locators.toml", "checkout.yaml")
            locators["login.submit"]  # LocatorSpec(kind='role', value='button', ...)
    """

    _entries: dict[str, _Entry] = field(default_factory=dict)

    @classmethod
    def load(cls, *paths: str | Path, base: Path | None = None) -> Locators:
        """Load files in order. A name defined in two places is an error, never an override."""
        entries: dict[str, _Entry] = {}
        for raw in paths:
            path = Path(raw)
            if base is not None and not path.is_absolute():
                path = base / path
            for name, spec, where in _read(path):
                if name in entries:
                    msg = (
                        f"{name!r} is defined twice: in {entries[name].where} and in {where}. "
                        "Rename one, or delete the copy."
                    )
                    raise LocatorFileError(msg)
                entries[name] = _Entry(spec, where)
        return cls(entries)

    def __getitem__(self, name: str) -> LocatorSpec:
        """Return the locator called ``name``, or say which names are close."""
        try:
            return self._entries[name].spec
        except KeyError:
            close = difflib.get_close_matches(name, self._entries, n=3)
            hint = f" Did you mean {', '.join(repr(c) for c in close)}?" if close else ""
            known = "" if self._entries else " No locator files are loaded."
            msg = f"No locator named {name!r}.{hint}{known}"
            raise LocatorNotFoundError(msg) from None

    def __iter__(self) -> Iterator[str]:
        return iter(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    def where(self, name: str) -> str:
        """Return the file (and row, for CSV and Excel) that defines ``name``."""
        return self._entries[name].where

    @property
    def same_element(self) -> list[list[str]]:
        """Groups of different names that find exactly the same element."""
        groups: dict[LocatorSpec, list[str]] = defaultdict(list)
        for name, entry in self._entries.items():
            groups[entry.spec].append(name)
        return [names for names in groups.values() if len(names) > 1]
