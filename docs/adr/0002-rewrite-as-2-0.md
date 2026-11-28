# 0002. Treat 2.0 as a rewrite that keeps the name and the thesis

- Status: Accepted
- Date: 2026-11-28

## Context

prodigyqa 1.x (last release 1.2.2, November 2019) no longer installs or runs
cleanly on a 2026 stack:

- `webdriver.Chrome(chrome_options=...)` was removed in Selenium 4.
- `skimage.measure.compare_ssim` was removed from scikit-image.
- `nose` is unmaintained, and pins such as `pandas==0.24.2` and
  `urllib3==1.25.7` do not install on current Pythons.
- Browsers are started in `TestCase.__init__` and closed in `__del__`, which
  leaks browsers and blocks parallel runs.
- Many helpers catch `BaseException` and carry on, which hides real failures.

The idea behind 1.x is still sound and still unclaimed in Python: one install
that covers UI, API and the non-functional checks a release needs.

## Decision

Build 2.0 as a rewrite on a `2.0` branch. Keep the package name, the PyPI
project and the "unified QA" thesis. Drop the 1.x modules from the 2.0 line
instead of porting them, and bring each capability back as an optional extra
when it is rebuilt on a current library (for example visual diff, file
compare and API testing). The 1.x code stays available on `master` and in the
`1.x` tags.

## Consequences

- 2.0 is a breaking release; `docs/migration.md` maps each 1.x feature to its
  2.0 replacement or its planned extra.
- Failures always surface. No helper swallows an exception.
- Users who need 1.x pin `prodigyqa<2`.
