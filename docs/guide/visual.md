---
title: "Visual regression testing in Python"
description: "Visual regression testing with pytest: compare screenshots with approved baselines, ignore anti-aliasing, mask changing areas and see changes drawn in red."
---

# Visual checks

The visual check compares a screenshot with an approved one, the baseline, and
fails when the page looks different. The report shows the baseline, the new
screenshot and what changed in red.

It compares the way pixelmatch does: colour changes count by how much they
show to the eye, and the soft edges of text that render a little differently
(anti-aliasing) don't count. They are drawn in yellow, so you can see them.

```bash
pip install 'prodigyqa[visual]'
```

## Pages by URL

```bash
prodigyqa check https://shop.example/ --update-baselines   # approve how it looks now
git add prodigyqa-baselines/                                # commit the baselines
prodigyqa check https://shop.example/                       # compare from now on
```

Once `prodigyqa-baselines/` exists, every page `prodigyqa check` loads is
compared, crawled pages too. A page with no baseline yet warns.

## In tests

```python
def test_checkout_looks_right(ui, visual):
    ui.open("https://shop.example/checkout")
    visual.check("checkout", mask=["#delivery-date"])
```

`visual.check(name)` screenshots the page the `ui` fixture has open, on
Playwright or Selenium, and compares it with the baseline called `name`. The
first run fails with the screenshot to look at; approve it with:

```bash
pytest --qa-update-baselines
```

To compare any image, pass it: `visual.check("logo", "out/logo.png")`.

## When a page changes

If the change is intended, approve it with `--update-baselines` (or
`--qa-update-baselines`) and commit the new baseline with the change. Your
review then shows the old and new images side by side.

## Settings

```toml
[tool.prodigyqa.visual]
baselines = "prodigyqa-baselines"   # relative to the config file
tolerance = 0.001                   # share of pixels that may change: 0.1%
threshold = 0.1                     # how far a pixel's colour may move first, 0 to 1
mask = ["#clock", ".ad"]            # parts to leave out on every page
```

## Same pixels, same place

Screenshots differ between operating systems, fonts and window sizes, so make
and check baselines in the same place: one CI image, or the
[docker executor](executors.md) on every machine. A size change fails with
both sizes in the message.

## Comparing two images

`compare_images` replaces 1.x `ImageCompare`:

```python
from prodigyqa.visual import compare_images

diff = compare_images("golden/logo.png", "out/logo.png")
assert diff.ratio < 0.001, f"{diff.changed} pixels changed in {diff.box}"
```

See [ADR 0021](../adr/0021-visual-check.md) for why it works this way.
