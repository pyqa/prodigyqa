# 0003. Package with pyproject.toml and uv, and support Python 3.11+

- Status: Accepted
- Date: 2026-11-28

## Context

1.x used `setup.py`, an unpinned `requirements.txt` that duplicated it, and
claimed Python 3.5 to 3.7. All three Pythons are long past end of life.

Checked on 2026-11-28:

- Python 3.10 reached end of life on 2026-10-01, and 3.10.22 was its final
  security release (PEP 619 and the python.org 3.10.22 release page). 3.11 is
  the oldest Python still receiving security fixes.
- `pytest` 9.2.0 (27 Oct 2026) and `playwright` 1.65.2 (14 Nov 2026) on PyPI.
- uv's own build backend, `uv_build`, has been stable since mid-2025 and is
  at 0.13.10 (24 Nov 2026). It builds pure-Python packages from a `src/`
  layout with no configuration.
- PEP 735 dependency groups (`[dependency-groups]`) are supported by uv and
  pip 25.1+, so development tools no longer need to be published as extras.

## Decision

- One `pyproject.toml` holds all metadata; `setup.py` and `requirements.txt`
  are gone.
- Build with `uv_build`, pinned to a minor range, with the package in
  `src/prodigyqa`.
- `requires-python = ">=3.11"` and CI tests 3.11 to 3.14. We considered 3.10
  as the original roadmap said, but starting a new major version on an
  end-of-life Python would put a security liability in the first release.
  3.11 also gives us `tomllib` for reading config without a dependency.
- The core install depends on pytest only. Browsers, axe-core and other heavy
  libraries live in optional extras such as `prodigyqa[ui]`.
- Development tools live in the `dev` dependency group; `uv.lock` is committed
  so CI and contributors resolve the same versions.

## Consequences

- `uv sync` gives a contributor a working environment in one command.
- Users on 3.10 stay on 1.x or upgrade Python.
- When 3.11 reaches end of life (October 2027) we drop it in the next minor.
