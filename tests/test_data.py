"""Data comparison: CSV, TSV, Excel, JSON and rows in memory."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from prodigyqa import cli
from prodigyqa.config import ConfigError, DataPair, load_config
from prodigyqa.data import DataFileError, assert_same, check_data, compare
from prodigyqa.data.load import cell, read_tables
from prodigyqa.results import Run, Status


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def workbook(path: Path, sheets: dict[str, list[list[object]]]) -> Path:
    import openpyxl

    book = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        sheet = book.active if first else book.create_sheet()
        assert sheet is not None
        sheet.title = name
        first = False
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


# --- cells -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("1.50", 1.5),
        (" 7 ", 7.0),
        ("-2e3", -2000.0),
        ("", None),
        (None, None),
        (3, 3.0),
        (True, True),
        ("1,000", "1,000"),
        ("nan", "nan"),
        ("12 apples", "12 apples"),
    ],
)
def test_cells_normalise_so_files_compare_alike(raw: object, want: object) -> None:
    assert cell(raw) == want


# --- tables ------------------------------------------------------------------------------


def test_identical_csv_files_match(tmp_path: Path) -> None:
    text = "id,name,price\n1,tea,2.50\n2,cake,4\n"
    diff = compare(write(tmp_path / "a.csv", text), write(tmp_path / "b.csv", text))
    assert diff.same
    assert diff.compared == 2
    assert "matches" in diff.report()
    assert diff.to_check().status is Status.PASSED


def test_changed_cells_say_row_column_and_both_values(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "id,name,price\n1,tea,2.50\n2,cake,4\n")
    b = write(tmp_path / "b.csv", "id,name,price\n1,tea,2.75\n2,pie,4\n")
    diff = compare(a, b)
    assert [(d.where, d.message) for d in diff.differences] == [
        ("row 2, price", "expected 2.5, got 2.75"),
        ("row 3, name", "expected 'cake', got 'pie'"),
    ]


def test_key_matches_rows_in_any_order_and_names_them(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "id,qty\n1,5\n2,6\n3,7\n")
    b = write(tmp_path / "b.csv", "id,qty\n3,7\n4,1\n1,9\n")
    diff = compare(a, b, key="id")
    found = {(d.where, d.message, d.kind) for d in diff.differences}
    assert found == {
        ("id=1, qty", "expected 5, got 9", "changed"),
        ("id=2", "row is missing", "missing"),
        ("id=4", "unexpected row", "extra"),
    }


def test_rows_without_a_key_compare_by_position(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "x\n1\n2\n3\n")
    b = write(tmp_path / "b.csv", "x\n1\n")
    diff = compare(a, b)
    assert [d.kind for d in diff.differences] == ["missing", "missing"]
    diff = compare(b, a)
    assert [d.where for d in diff.differences] == ["row 3", "row 4"]


def test_missing_and_extra_columns_are_reported_and_ignored_ones_are_not(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "id,name,updated\n1,tea,mon\n")
    b = write(tmp_path / "b.csv", "id,label,updated\n1,tea,tue\n")
    diff = compare(a, b, ignore=["updated"])
    assert [d.message for d in diff.differences] == [
        "column 'name' is missing",
        "unexpected column 'label'",
    ]


def test_tolerance_allows_small_numeric_drift(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "v\n1.000\n")
    b = write(tmp_path / "b.csv", "v\n1.004\n")
    assert not compare(a, b).same
    assert compare(a, b, tolerance=0.01).same


def test_duplicate_keys_are_a_difference_not_a_silent_overwrite(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "id,v\n1,a\n")
    b = write(tmp_path / "b.csv", "id,v\n1,a\n1,b\n")
    diff = compare(a, b, key="id")
    assert [d.kind for d in diff.differences] == ["duplicate-key"]
    assert "rows 2 and 3" in diff.differences[0].message


def test_a_missing_key_column_is_an_error_with_the_columns(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "id,v\n1,a\n")
    b = write(tmp_path / "b.csv", "code,v\n1,a\n")
    with pytest.raises(DataFileError, match=r"key column.*id.*Columns: code, v"):
        compare(a, b, key="id")


def test_semicolon_csv_tsv_and_blank_lines_are_read(tmp_path: Path) -> None:
    a = write(tmp_path / "a.csv", "id;v\n1;2,5\n\n2;3\n")
    b = write(tmp_path / "b.tsv", "id\tv\n1\t2,5\n2\t3\n")
    assert compare(a, b).same


def test_headers_must_be_named_and_unique(tmp_path: Path) -> None:
    with pytest.raises(DataFileError, match="column 2 has no name"):
        read_tables(write(tmp_path / "a.csv", "id,\n1,2\n"))
    with pytest.raises(DataFileError, match="appears twice"):
        read_tables(write(tmp_path / "b.csv", "id,id\n1,2\n"))
    assert read_tables(write(tmp_path / "c.csv", ""))[""].rows == ()


def test_excel_and_csv_compare_by_value(tmp_path: Path) -> None:
    book = workbook(tmp_path / "a.xlsx", {"Orders": [["id", "total"], [1, 2.5], [2, 4]]})
    csv_file = write(tmp_path / "b.csv", "id,total\n1,2.50\n2,4.0\n")
    assert compare(book, csv_file).same
    assert compare(csv_file, book, key="id").same


def test_workbooks_compare_sheet_by_sheet(tmp_path: Path) -> None:
    a = workbook(tmp_path / "a.xlsx", {"One": [["x"], [1]], "Two": [["y"], [2]]})
    b = workbook(tmp_path / "b.xlsx", {"One": [["x"], [1]], "Three": [["y"], [2]]})
    diff = compare(a, b)
    assert {(d.where, d.kind) for d in diff.differences} == {
        ("Two!", "missing"),
        ("Three!", "extra"),
    }
    c = workbook(tmp_path / "c.xlsx", {"One": [["x"], [5]], "Two": [["y"], [2]]})
    diff = compare(a, c)
    assert [d.where for d in diff.differences] == ["One!row 2, x"]
    assert compare(a, c, sheet="Two").same


def test_unknown_sheet_lists_the_sheets(tmp_path: Path) -> None:
    a = workbook(tmp_path / "a.xlsx", {"One": [["x"], [1]]})
    with pytest.raises(DataFileError, match=r"no sheet called 'Nope'\. Sheets: One"):
        compare(a, a, sheet="Nope")


def test_a_csv_against_a_multi_sheet_book_compares_the_first_sheet(tmp_path: Path) -> None:
    book = workbook(tmp_path / "a.xlsx", {"One": [["x"], [1]], "Two": [["y"], [2]]})
    csv_file = write(tmp_path / "b.csv", "x\n1\n")
    diff = compare(book, csv_file)
    assert [(d.where, d.kind) for d in diff.differences] == [("Two!", "missing")]


def test_rows_in_memory_compare_with_a_file(tmp_path: Path) -> None:
    golden = write(tmp_path / "golden.csv", "id,name\n1,tea\n2,cake\n")
    rows = [{"id": 2, "name": "cake"}, {"id": 1, "name": "tea"}]
    assert compare(golden, rows, key="id").same
    with pytest.raises(DataFileError, match="list of dicts"):
        compare(golden, {"id": 1})


def test_json_list_of_objects_compares_with_a_table(tmp_path: Path) -> None:
    golden = write(tmp_path / "golden.csv", "id,name\n1,tea\n")
    actual = write(tmp_path / "out.json", json.dumps([{"id": 1, "name": "tea"}]))
    assert compare(golden, actual).same
    bad = write(tmp_path / "bad.json", json.dumps({"id": 1}))
    with pytest.raises(DataFileError, match="list of objects"):
        compare(golden, bad)
    worse = write(tmp_path / "worse.json", json.dumps([1, 2]))
    with pytest.raises(DataFileError, match="every item must be an object"):
        compare(golden, worse)


# --- JSON trees --------------------------------------------------------------------------


def test_json_differences_have_paths(tmp_path: Path) -> None:
    a = {"order": {"id": 7, "items": [{"sku": "A", "qty": 1}], "note": "x"}, "v": 1}
    b = {"order": {"id": 7, "items": [{"sku": "A", "qty": 2}, {"sku": "B", "qty": 1}]}, "w": 2}
    diff = compare(a, b)
    found = {(d.where, d.message) for d in diff.differences}
    assert found == {
        ("$.order.items[0].qty", "expected 1, got 2"),
        ("$.order.items[1]", "unexpected ({'sku': 'B', 'qty': 1})"),
        ("$.order.note", "missing (expected 'x')"),
        ("$.v", "missing (expected 1)"),
        ("$.w", "unexpected (2)"),
    }


def test_json_types_matter_but_int_and_float_are_one_number() -> None:
    assert compare({"a": 1}, {"a": 1.0}).same
    diff = compare({"a": 1}, {"a": "1"})
    assert diff.differences[0].message == "expected 1, got '1'"
    assert not compare({"a": True}, {"a": 1}).same
    assert compare({"a": float("nan")}, {"a": float("nan")}).same


def test_json_list_items_match_by_key_in_any_order() -> None:
    a = [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}]
    b = [{"id": 3, "v": "c"}, {"id": 1, "v": "z"}]
    diff = compare(a, b, key="id")
    found = {(d.where, d.kind) for d in diff.differences}
    assert found == {("$[id=1].v", "changed"), ("$[id=2]", "missing"), ("$[id=3]", "extra")}


def test_json_ignore_by_name_and_by_path_with_wildcards() -> None:
    a = {"meta": {"at": 1}, "items": [{"id": 1, "seen": 1}], "seen": 0}
    b = {"meta": {"at": 2}, "items": [{"id": 1, "seen": 9}], "seen": 5}
    assert compare(a, b, ignore=["$.meta", "seen"]).same
    assert compare(a, b, ignore=["$.meta.at", "$.items[*].seen", "$.seen"]).same
    assert not compare(a, b, ignore=["$.meta"]).same
    assert compare({"x": 1}, {"x": 1, "noise": 2}, ignore=["noise"]).same
    assert compare({"x": 1, "noise": 2}, {"x": 1}, ignore=["$.noise"]).same


def test_json_and_json_lines_files(tmp_path: Path) -> None:
    a = write(tmp_path / "a.json", json.dumps([{"x": 1}, {"x": 2}]))
    b = write(tmp_path / "b.jsonl", '{"x": 1}\n\n{"x": 2}\n')
    assert compare(a, b).same
    broken = write(tmp_path / "c.json", "{nope")
    with pytest.raises(DataFileError, match="not valid JSON"):
        compare(a, broken)


def test_unknown_types_and_missing_files_say_what_works(tmp_path: Path) -> None:
    with pytest.raises(DataFileError, match=r"Use \.csv"):
        compare(write(tmp_path / "a.txt", "x"), {"x": 1})
    with pytest.raises(DataFileError, match="doesn't exist"):
        compare(tmp_path / "nope.json", {"x": 1})


def test_long_values_are_shortened_in_messages() -> None:
    diff = compare({"a": "x" * 200}, {"a": "y"})
    assert len(diff.differences[0].message) < 100
    diff = compare({"a": list(range(100))}, {})
    assert "..." in diff.differences[0].message


def test_only_the_first_hundred_differences_are_kept_but_all_are_counted() -> None:
    diff = compare(list(range(150)), [-1] * 150)
    assert diff.total == 150
    assert len(diff.differences) == 100
    assert "and 130 more" in diff.report()


# --- in tests and in the report ----------------------------------------------------------


def test_assert_same_fails_with_the_differences(tmp_path: Path) -> None:
    golden = write(tmp_path / "g.json", json.dumps({"total": 10}))
    assert_same(golden, {"total": 10})
    with pytest.raises(AssertionError, match=r"\$.total: expected 10, got 11"):
        assert_same(golden, {"total": 11})


def test_a_diff_becomes_a_failed_check_with_findings() -> None:
    check = compare({"a": 1}, {"a": 2}).to_check()
    assert check.status is Status.FAILED
    assert check.findings[0].where == "$.a"
    assert "update expected data" in check.hint
    assert check.metrics["differences"] == 1


def test_config_pairs_resolve_against_the_config_folder(tmp_path: Path) -> None:
    write(tmp_path / "golden.csv", "id\n1\n")
    write(tmp_path / "out.csv", "id\n2\n")
    write(tmp_path / "same.csv", "id\n1\n")
    results = check_data(
        [
            DataPair("golden.csv", "same.csv"),
            DataPair("golden.csv", "out.csv"),
            DataPair("golden.csv", "nothing.csv"),
            DataPair("absent.csv", "out.csv"),
            DataPair("golden.csv", "out.csv", key=("nope",)),
        ],
        tmp_path,
    )
    assert [r.status for r in results] == [
        Status.PASSED,
        Status.FAILED,
        Status.FAILED,
        Status.ERRORED,
        Status.ERRORED,
    ]
    assert results[1].target == "golden.csv vs out.csv"
    assert "Run the step that writes it" in results[2].hint
    assert "copy it to absent.csv" in results[3].hint


def test_config_reads_data_pairs(tmp_path: Path) -> None:
    write(
        tmp_path / "prodigyqa.toml",
        '[[data]]\nexpected = "g.csv"\nactual = "o.csv"\nkey = "id"\ntolerance = 0.5\n'
        'ignore = ["at"]\nsheet = "S"\n',
    )
    config = load_config(tmp_path)
    assert config.data == (DataPair("g.csv", "o.csv", ("id",), ("at",), 0.5, "S"),)


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ("data = 3\n", "list of tables"),
        ('[[data]]\nexpected = "a"\n', "needs expected and actual"),
        ('[[data]]\nexpected = "a"\nactual = "b"\nkeys = "id"\n', "unknown data key"),
        ('[[data]]\nexpected = "a"\nactual = "b"\ntolerance = -1\n', "tolerance"),
    ],
)
def test_config_data_mistakes_say_how_to_fix_them(tmp_path: Path, body: str, match: str) -> None:
    write(tmp_path / "prodigyqa.toml", body)
    with pytest.raises(ConfigError, match=match):
        load_config(tmp_path)


def test_config_accepts_a_single_data_table(tmp_path: Path) -> None:
    write(tmp_path / "prodigyqa.toml", '[data]\nexpected = "a.csv"\nactual = "b.csv"\n')
    assert load_config(tmp_path).data == (DataPair("a.csv", "b.csv"),)


def test_cli_compare_writes_one_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "g.csv", "id\n1\n")
    write(tmp_path / "o.csv", "id\n2\n")
    code = cli.main(["check", "--compare", "g.csv", "o.csv", "--report", "r"])
    assert code == cli.EXIT_FAILED
    out = capsys.readouterr().out
    assert "data-compare (g.csv vs o.csv)" in out
    run = Run.load(tmp_path / "r" / "results.json")
    assert [c.name for c in run.checks] == ["data-compare"]


def test_cli_uses_config_pairs_instead_of_project_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "g.csv", "id\n1\n")
    write(tmp_path / "o.csv", "id\n1\n")
    write(tmp_path / "prodigyqa.toml", '[[data]]\nexpected = "g.csv"\nactual = "o.csv"\n')
    assert cli.main(["check", "--report", "r"]) == cli.EXIT_OK
    assert [c.name for c in Run.load(tmp_path / "r" / "results.json").checks] == ["data-compare"]


def test_plugin_compares_config_pairs_after_the_tests(pytester: pytest.Pytester) -> None:
    pytester.makefile(".toml", prodigyqa='[[data]]\nexpected = "g.json"\nactual = "out.json"\n')
    pytester.makefile(".json", g='{"n": 1}')
    pytester.makepyfile(
        """
        from pathlib import Path

        def test_writes_output():
            Path("out.json").write_text('{"n": 2}')
        """
    )
    result = pytester.runpytest("--qa-nfr", "--qa-report=r")
    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    run = Run.load(pytester.path / "r" / "results.json")
    compared = [c for c in run.checks if c.name == "data-compare"]
    assert compared[0].findings[0].where == "$.n"
    plain = pytester.runpytest("--qa-report=r2")
    assert plain.ret == pytest.ExitCode.OK
