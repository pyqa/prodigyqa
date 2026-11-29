# 0021. Check how pages look against approved baselines, in pure Python first

- Status: Accepted
- Date: 2026-11-29

## Context

1.x had `ImageCompare`, which scored two images with SSIM and left the
engineer to decide what score was bad. Since 2.0.0 the report has listed the
visual check as planned and skipped, so it never implied coverage it lacked.

What a visual check needs is not a score but an answer: does this page still
look like the one we approved, and if not, where did it change?

What we weighed (checked 2026-11-29):

- Pillow 13.0 is current on PyPI (Python 3.11 and later). `ImageChops`
  computes per-pixel differences in C, so a pure-Python check stays fast for
  screenshots: about 40 ms for a 1280x720 page with 500 changed pixels,
  reading and writing the PNGs included, measured in a development container.
- Pixel diffs flag anti-aliasing and colour noise unless each pixel may move a
  little before it counts. A per-pixel threshold and a small share of pixels
  allowed to change handle that; SSIM adds a dependency and a number that is
  hard to explain in a failure message.
- Playwright's `page.screenshot()` and Selenium's `get_screenshot_as_png()`
  both return PNGs of the viewport. Animations, transitions and the text
  cursor make the same page differ between shots; a style that turns them off
  just before the shot makes it repeatable.
- Screenshots differ between operating systems, fonts and window sizes, so a
  baseline is only comparable with shots from the same setup.
- A faster core, in Rust for example, could replace the comparison later. It
  should not change where baselines live, what the check reports or how tests
  call it.

## Decision

- A baseline is a PNG in `prodigyqa-baselines/` (`[tool.prodigyqa.visual]
  baselines`), named from the test's name or the page's URL, and committed
  with the code. `--update-baselines` (CLI) and `--qa-update-baselines`
  (pytest) approve how things look now; nothing is approved silently.
- The check fails when more than `tolerance` of the pixels (0.1% by default)
  moved by more than `threshold` of the colour range (10%), or when the size
  changed. The message says how much changed and where; the report shows the
  baseline, the new screenshot and the changes in red.
- `mask` lists CSS selectors to leave out, like a clock or an ad: their boxes
  are painted the same in both images before comparing.
- In tests, the `visual` fixture checks the `ui` page, on either backend, or
  any image: `visual.check("checkout")`. A missing baseline fails the test,
  with the screenshot to look at.
- `prodigyqa check URL` screenshots every page once the baselines directory
  exists (or with `--update-baselines`). A page with no baseline warns. Before
  that, one skipped `visual` check says how to start.
- The comparison sits behind a `Comparer` protocol: two PNGs and masks in, a
  `Diff` out. `PillowComparer` is the default. `compare_images()` is the
  replacement for `ImageCompare`.
- Pillow comes with the `visual` extra.

## Consequences

- One command approves and one command checks; failures point at the pixels
  that moved.
- Baselines are tied to the browser, operating system and window size that
  made them. Teams make and check them in the same place, such as the `docker`
  executor (ADR 0020) or one CI image.
- Screenshots are of the viewport, not the full page, the same on both
  backends.
- A faster comparer can replace `PillowComparer` by implementing `Comparer`,
  with no change to baselines, reports or tests.
