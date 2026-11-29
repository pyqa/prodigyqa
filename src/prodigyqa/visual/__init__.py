"""Visual checks: compare screenshots with approved baselines.

* :func:`compare_images` compares two image files or PNGs (1.x ``ImageCompare``).
* :func:`check_image` holds a screenshot to its approved baseline and returns
  one ``visual`` check, with the images the report shows when it drifts.
* The ``visual`` pytest fixture does both for the page the ``ui`` fixture has
  open: ``visual.check("checkout")``.
"""

from prodigyqa.visual.check import (
    CAPTURE_JS,
    PageShots,
    check_image,
    not_set_up,
    slug,
    url_name,
)
from prodigyqa.visual.compare import (
    INSTALL_HINT,
    Box,
    Comparer,
    Diff,
    PixelmatchComparer,
    VisualUnavailableError,
    compare_images,
)

__all__ = [
    "CAPTURE_JS",
    "INSTALL_HINT",
    "Box",
    "Comparer",
    "Diff",
    "PageShots",
    "PixelmatchComparer",
    "VisualUnavailableError",
    "check_image",
    "compare_images",
    "not_set_up",
    "slug",
    "url_name",
]
