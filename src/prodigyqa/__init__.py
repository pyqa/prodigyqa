"""prodigyqa: one pytest run, one verdict for every functional and non-functional check."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("prodigyqa")
except PackageNotFoundError:  # pragma: no cover - only when running from a raw checkout
    __version__ = "0.0.0"

__all__ = ["__version__"]
