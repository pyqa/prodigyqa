import prodigyqa


def test_version_is_exposed() -> None:
    assert prodigyqa.__version__.startswith("2.")
