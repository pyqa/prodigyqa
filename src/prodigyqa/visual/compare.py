"""Compare two screenshots pixel by pixel, and draw where they differ.

The comparison sits behind :class:`Comparer`, so a faster core can replace
:class:`PillowComparer` without changing the check, the baselines or the
report: it takes two PNG images and the boxes to leave out, and returns a
:class:`Diff`.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from PIL import Image as PILImage

INSTALL_HINT = "The visual check needs the visual extra: pip install 'prodigyqa[visual]'"

Box = tuple[int, int, int, int]
"""A rectangle in image pixels: left, top, right, bottom."""

ImageInput = bytes | str | Path
"""A PNG as bytes, or the path to an image file."""


class VisualUnavailableError(ImportError):
    """Pillow is not installed. The message says how to install it."""


@dataclass(frozen=True)
class Diff:
    """How two images differ.

    Attributes:
        expected_size: The approved image's width and height.
        actual_size: The new image's width and height.
        changed: How many pixels differ by more than the threshold.
        box: The smallest rectangle around every changed pixel, or ``None``.
        image: A PNG of the new image with the changes in red, or ``None``
            when nothing changed or the sizes differ.
    """

    expected_size: tuple[int, int]
    actual_size: tuple[int, int]
    changed: int
    box: Box | None = None
    image: bytes | None = None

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
        it counts as changed, so anti-aliasing and colour noise don't.
        """


def require_pillow() -> None:
    """Raise :class:`VisualUnavailableError`, with the install command, if Pillow is missing."""
    try:
        import PIL  # noqa: F401
    except ImportError as exc:
        raise VisualUnavailableError(INSTALL_HINT) from exc


class PillowComparer:
    """The comparison in pure Python, with Pillow doing the per-pixel work in C."""

    name = "pillow"

    def compare(
        self, expected: bytes, actual: bytes, *, threshold: float, masks: Sequence[Box] = ()
    ) -> Diff:
        """Compare the two images. See :meth:`Comparer.compare`."""
        require_pillow()
        from PIL import Image, ImageChops, ImageDraw, ImageOps

        before = _flatten(Image.open(io.BytesIO(expected)))
        after = _flatten(Image.open(io.BytesIO(actual)))
        if before.size != after.size:
            return Diff(before.size, after.size, changed=0)
        for image in (before, after):
            draw = ImageDraw.Draw(image)
            for box in masks:
                draw.rectangle(box, fill=(255, 0, 255))
        difference = ImageChops.difference(before, after)
        red, green, blue = difference.split()
        largest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        cutoff = round(max(0.0, min(threshold, 1.0)) * 255)
        changed_mask = largest.point(lambda value: 255 if value > cutoff else 0)
        changed = changed_mask.histogram()[255]
        if not changed:
            return Diff(before.size, after.size, changed=0)
        faded = Image.blend(ImageOps.grayscale(after).convert("RGB"), _white(after.size), 0.6)
        faded.paste((230, 0, 0), mask=changed_mask)
        drawn = io.BytesIO()
        faded.save(drawn, format="PNG")
        found = changed_mask.getbbox()
        around = (found[0], found[1], found[2], found[3]) if found else None
        return Diff(before.size, after.size, changed=changed, box=around, image=drawn.getvalue())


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
    require_pillow()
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
    engine = comparer or PillowComparer()
    return engine.compare(
        read_image(expected), read_image(actual), threshold=threshold, masks=masks
    )
