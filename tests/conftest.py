import pytest

pytest_plugins = ["pytester"]


@pytest.fixture
def pytester(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> pytest.Pytester:
    """Keep pytest-playwright out of nested pytester runs.

    pytest-playwright opens a soft-assertion scope around every test call, and
    scopes can't nest, so an in-process run inside a test would fail. pytester
    clears PYTEST_ADDOPTS when it starts, so set it after.
    """
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:playwright")
    return pytester
