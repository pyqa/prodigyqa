from __future__ import annotations

from pathlib import Path

import pytest

from prodigyqa.config import Config, ConfigError, load_config


def test_no_config_means_defaults(tmp_path: Path) -> None:
    assert load_config(tmp_path) == Config()


def test_pyproject_table_is_read_from_a_parent(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.prodigyqa]\nurls = "https://a.example/"\nprofile = "release"\n'
        "[tool.prodigyqa.thresholds]\nlcp_ms = 3000\n"
    )
    child = tmp_path / "tests"
    child.mkdir()
    config = load_config(child)
    assert config.urls == ("https://a.example/",)
    assert config.profile == "release"
    assert config.thresholds.lcp_ms == 3000
    assert config.source == tmp_path / "pyproject.toml"


def test_pyproject_without_our_table_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n")
    assert load_config(tmp_path).source is None


def test_prodigyqa_toml_wins(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[tool.prodigyqa]\nurls = ["https://a/"]\n')
    (tmp_path / "prodigyqa.toml").write_text('urls = ["https://b/"]\nlocators = "ui.toml"\n')
    config = load_config(tmp_path)
    assert config.urls == ("https://b/",)
    assert config.locators == ("ui.toml",)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("urlz = []", "unknown key"),
        ('profile = "strict"', "profile must be"),
        ("thresholds = 3", "thresholds must be a table"),
        ("[thresholds]\nlcp = 1", "Unknown threshold"),
        ("urls = [1]", "urls must be"),
        ("urls = [", "prodigyqa.toml"),
    ],
)
def test_mistakes_say_where_and_what(tmp_path: Path, text: str, message: str) -> None:
    (tmp_path / "prodigyqa.toml").write_text(text)
    with pytest.raises(ConfigError, match=message):
        load_config(tmp_path)
