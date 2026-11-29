"""Compare two screenshots pixel by pixel, and draw where they differ.

The comparison sits behind :class:`Comparer`, so a faster core can replace
:class:`PixelmatchComparer` without changing the check, the baselines or the
report: it takes two PNG images and the boxes to leave out, and returns a
:class:`Diff`.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from PIL import Image as PILImage

INSTALL_HINT = "The visual check needs the visual extra: pip install 'prodigyqa[visual]'"

Box = tuple[int, int, int, int]
"""A rectangle in image pixels: left, top, right, bottom."""

ImageInput = bytes | str | Path
"""A PNG as bytes, or the path to an image file."""


class VisualUnavailableError(ImportError):
    """Pillow or numpy is not installed. The message says how to install them."""


@dataclass(frozen=True)
class Diff:
    """How two images differ.

    Attributes:
        expected_size: The approved image's width and height.
        actual_size: The new image's width and height.
        changed: How many pixels differ by more than the threshold.
        box: The smallest rectangle around every changed pixel, or ``None``.
        image: A PNG of the new image with the changes in red and anti-aliasing
            in yellow, or ``None`` when nothing changed or the sizes differ.
        antialiased: How many differing pixels were anti-aliasing, which
            doesn't count as a change.
    """

    expected_size: tuple[int, int]
    actual_size: tuple[int, int]
    changed: int
    box: Box | None = None
    image: bytes | None = None
    antialiased: int = 0

    @property
    def size_changed(self) -> bool:
        """Whether the two images are different sizes, so no pixel could be compared."""
        return self.expected_size != self.actual_size

    @property
    def ratio(self) -> float:
        """The share of pixels that changed, from 0 to 1. Different sizes count as 1."""
        if self.size_changed:
            return 1.0
        width, height = self.actual_size
        return self.changed / (width * height) if width and height else 0.0


@runtime_checkable
class Comparer(Protocol):
    """Compares two PNG images. See the module docstring."""

    name: str

    def compare(
        self, expected: bytes, actual: bytes, *, threshold: float, masks: Sequence[Box]
    ) -> Diff:
        """Compare ``actual`` with ``expected``, leaving out ``masks``.

        ``threshold`` is how far a pixel's colour may move, from 0 to 1, before
        it counts as changed, so colour noise doesn't.
        """


def require_visual() -> None:
    """Raise :class:`VisualUnavailableError`, with the fix, when Pillow or numpy is missing."""
    try:
        import numpy  # noqa: F401
        import PIL  # noqa: F401
    except ImportError as exc:
        raise VisualUnavailableError(INSTALL_HINT) from exc


_MAX_DELTA = 35215.0
"""The largest colour difference in YIQ space, between black and white."""

_CHANGED = (230, 0, 0)
_ANTIALIASED = (255, 200, 0)


class PixelmatchComparer:
    """Compares like pixelmatch does, in numpy.

    A pixel counts as changed when its colour moved further than
    ``threshold`` in YIQ space, which weighs brightness the way eyes do.
    A pixel on the edge of a shape that only shifted shade, as anti-aliasing
    does when fonts render a little differently, doesn't count.
    """

    name = "pixelmatch"

    def compare(
        self, expected: bytes, actual: bytes, *, threshold: float, masks: Sequence[Box] = ()
    ) -> Diff:
        """Compare the two images. See :meth:`Comparer.compare`."""
        require_visual()
        import numpy as np
        from PIL import Image, ImageDraw, ImageOps

        before = _flatten(Image.open(io.BytesIO(expected)))
        after = _flatten(Image.open(io.BytesIO(actual)))
        if before.size != after.size:
            return Diff(before.size, after.size, changed=0)
        for image in (before, after):
            draw = ImageDraw.Draw(image)
            for box in masks:
                draw.rectangle(box, fill=(255, 0, 255))
        old = np.asarray(before, dtype=np.int32)
        new = np.asarray(after, dtype=np.int32)
        old_key, new_key = _pack(old), _pack(new)
        ys, xs = np.nonzero(old_key != new_key)
        if not len(xs):
            return Diff(before.size, after.size, changed=0)
        cutoff = _MAX_DELTA * max(0.0, min(threshold, 1.0)) ** 2
        far = _yiq_delta(old[ys, xs].astype(np.float64), new[ys, xs].astype(np.float64)) > cutoff
        ys, xs = ys[far], xs[far]
        old_y, new_y = _luma(old.astype(np.float64)), _luma(new.astype(np.float64))
        aa = _antialiased(old_key, old_y, new_key, xs, ys)
        rest = ~aa
        aa[rest] = _antialiased(new_key, new_y, old_key, xs[rest], ys[rest])
        cx, cy = xs[~aa], ys[~aa]
        if not len(cx):
            return Diff(before.size, after.size, changed=0, antialiased=int(aa.sum()))
        faded = np.asarray(
            Image.blend(ImageOps.grayscale(after).convert("RGB"), _white(after.size), 0.6)
        ).copy()
        faded[ys[aa], xs[aa]] = _ANTIALIASED
        faded[cy, cx] = _CHANGED
        drawn = io.BytesIO()
        Image.fromarray(faded).save(drawn, format="PNG")
        around = (int(cx.min()), int(cy.min()), int(cx.max()) + 1, int(cy.max()) + 1)
        return Diff(
            before.size,
            after.size,
            changed=len(cx),
            box=around,
            image=drawn.getvalue(),
            antialiased=int(aa.sum()),
        )


def _pack(rgb: Any) -> Any:
    """One integer per pixel, so two pixels compare in one step."""
    return (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]


def _luma(rgb: Any) -> Any:
    return rgb[..., 0] * 0.29889531 + rgb[..., 1] * 0.58662247 + rgb[..., 2] * 0.11448223


def _yiq_delta(a: Any, b: Any) -> Any:
    """How far apart two colours look, from 0 to 35215, weighing brightness most."""
    y = _luma(a) - _luma(b)
    i = (a[..., 0] - b[..., 0]) * 0.59597799 - (a[..., 1] - b[..., 1]) * 0.27417610
    i -= (a[..., 2] - b[..., 2]) * 0.32180189
    q = (a[..., 0] - b[..., 0]) * 0.21147017 - (a[..., 1] - b[..., 1]) * 0.52261711
    q += (a[..., 2] - b[..., 2]) * 0.31114694
    return 0.5053 * y * y + 0.299 * i * i + 0.1957 * q * q


_AROUND = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)]


def _on_edge(xs: Any, ys: Any, width: int, height: int) -> Any:
    return (xs == 0) | (xs == width - 1) | (ys == 0) | (ys == height - 1)


def _many_siblings(key: Any, xs: Any, ys: Any) -> Any:
    """Whether more than two neighbours are exactly the same colour as each pixel."""
    import numpy as np

    height, width = key.shape
    same = _on_edge(xs, ys, width, height).astype(np.int32)
    centre = key[ys, xs]
    for dx, dy in _AROUND:
        nx, ny = xs + dx, ys + dy
        inside = (nx >= 0) & (nx < width) & (ny >= 0) & (ny < height)
        same += inside & (key[np.clip(ny, 0, height - 1), np.clip(nx, 0, width - 1)] == centre)
    return same > 2


def _antialiased(key: Any, luma: Any, other: Any, xs: Any, ys: Any) -> Any:
    """Which pixels look like anti-aliasing in one image.

    That is a step between a darker and a lighter neighbour, either of which
    sits in a flat area of both images.
    """
    import numpy as np

    height, width = key.shape
    count = len(xs)
    flat = _on_edge(xs, ys, width, height).astype(np.int32)
    centre = luma[ys, xs]
    darkest, lightest = np.zeros(count), np.zeros(count)
    dark_x, dark_y = np.zeros(count, np.intp), np.zeros(count, np.intp)
    light_x, light_y = np.zeros(count, np.intp), np.zeros(count, np.intp)
    for dx, dy in _AROUND:
        nx, ny = xs + dx, ys + dy
        inside = (nx >= 0) & (nx < width) & (ny >= 0) & (ny < height)
        step = centre - luma[np.clip(ny, 0, height - 1), np.clip(nx, 0, width - 1)]
        flat += inside & (step == 0)
        lower = inside & (step != 0) & (step < darkest)
        higher = inside & (step != 0) & ~lower & (step > lightest)
        darkest = np.where(lower, step, darkest)
        dark_x, dark_y = np.where(lower, nx, dark_x), np.where(lower, ny, dark_y)
        lightest = np.where(higher, step, lightest)
        light_x, light_y = np.where(higher, nx, light_x), np.where(higher, ny, light_y)
    found = np.zeros(count, dtype=bool)
    maybe = np.nonzero((flat <= 2) & (darkest != 0) & (lightest != 0))[0]
    if len(maybe):
        dx_, dy_ = dark_x[maybe], dark_y[maybe]
        lx_, ly_ = light_x[maybe], light_y[maybe]
        dark = _many_siblings(key, dx_, dy_) & _many_siblings(other, dx_, dy_)
        light = _many_siblings(key, lx_, ly_) & _many_siblings(other, lx_, ly_)
        found[maybe] = dark | light
    return found


def _flatten(image: PILImage.Image) -> PILImage.Image:
    """Put a transparent image on white, so transparency compares as what people see."""
    from PIL import Image

    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(white, rgba).convert("RGB")
    return image.convert("RGB")


def _white(size: tuple[int, int]) -> PILImage.Image:
    from PIL import Image

    return Image.new("RGB", size, (255, 255, 255))


def read_image(image: ImageInput) -> bytes:
    """The PNG bytes of ``image``: bytes as they are, or a file of any format Pillow reads."""
    if isinstance(image, bytes):
        return image
    path = Path(image)
    if path.suffix.lower() == ".png":
        return path.read_bytes()
    require_visual()
    from PIL import Image

    out = io.BytesIO()
    with Image.open(path) as opened:
        opened.save(out, format="PNG")
    return out.getvalue()


def compare_images(
    expected: ImageInput,
    actual: ImageInput,
    *,
    threshold: float = 0.1,
    masks: Sequence[Box] = (),
    comparer: Comparer | None = None,
) -> Diff:
    """Compare two images, as files or PNG bytes, and say how much changed.

    Example:
        .. code-block:: python

            diff = compare_images("golden/logo.png", "out/logo.png")
            assert diff.ratio < 0.001, f"{diff.changed} pixels changed in {diff.box}"
    """
    engine = comparer or PixelmatchComparer()
    return engine.compare(
        read_image(expected), read_image(actual), threshold=threshold, masks=masks
    )
