from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor, log2
from pathlib import Path

import pyvips
from PySide6.QtGui import QImage, QPixmap

from app.core.image_region import PixelBounds


DEFAULT_TILE_SIZE = 512
DEFAULT_VIPS_CACHE_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class TileKey:
    version: int
    level: int
    column: int
    row: int


class TiledImageSource:
    """Lazy libvips-backed image source for very large raster images.

    Coordinates exposed by this class are always relative to the current crop.
    libvips keeps the source lazy and only evaluates the requested region when a
    tile, preview, or export is actually requested.
    """

    def __init__(self, path: Path, tile_size: int = DEFAULT_TILE_SIZE) -> None:
        self.path = Path(path)
        if tile_size < 128:
            raise ValueError("tile_size must be at least 128 pixels")

        self.tile_size = tile_size

        # Keep the operation cache bounded. The old implementation could create
        # multiple large temporary RGBA buffers on the GUI thread; libvips is
        # demand-driven, but its own cache still needs a ceiling for 300MB+ files.
        pyvips.cache_set_max_mem(DEFAULT_VIPS_CACHE_BYTES)
        pyvips.cache_set_max(512)
        pyvips.cache_set_max_files(32)

        self._source = pyvips.Image.new_from_file(str(self.path), access="random")
        width, height = int(self._source.width), int(self._source.height)
        if width <= 0 or height <= 0:
            raise ValueError("image has invalid dimensions")

        self._original_bounds = PixelBounds(0, 0, width, height)
        self._current_bounds = self._original_bounds
        self._version = 0
        self._level_images: list[pyvips.Image] = []
        self._rebuild_level_images()

    @property
    def original_bounds(self) -> PixelBounds:
        return self._original_bounds

    @property
    def width(self) -> int:
        return self._current_bounds.width

    @property
    def height(self) -> int:
        return self._current_bounds.height

    @property
    def bounds(self) -> PixelBounds:
        return self._current_bounds

    @property
    def version(self) -> int:
        return self._version

    @property
    def max_level(self) -> int:
        largest = max(self.width, self.height)
        if largest <= self.tile_size:
            return 0
        return max(0, ceil(log2(largest / self.tile_size)))

    def apply_crop(self, bounds: PixelBounds) -> None:
        self._current_bounds = self._to_original_bounds(bounds)
        self._version += 1
        self._rebuild_level_images()

    def level_for_scale(self, image_to_widget_scale: float) -> int:
        """Choose the finest pyramid level that does not undersample the view."""
        if image_to_widget_scale <= 0 or image_to_widget_scale >= 1.0:
            return 0
        level = floor(log2(1.0 / image_to_widget_scale))
        return max(0, min(self.max_level, level))

    def tile_key(self, level: int, column: int, row: int) -> TileKey:
        self._validate_level(level)
        if column < 0 or row < 0:
            raise ValueError("tile coordinates must be non-negative")
        return TileKey(self._version, level, column, row)

    def tile_bounds(self, key: TileKey) -> PixelBounds:
        if key.version != self._version:
            raise ValueError("stale tile key")
        self._validate_level(key.level)

        span = self.tile_size * (1 << key.level)
        left = key.column * span
        top = key.row * span
        right = min(self.width, left + span)
        bottom = min(self.height, top + span)
        if left >= self.width or top >= self.height or right <= left or bottom <= top:
            raise ValueError("tile is outside the current image bounds")
        return PixelBounds(left, top, right, bottom)

    def tile_keys_for_bounds(self, bounds: PixelBounds, level: int, margin: int = 0) -> list[TileKey]:
        self._validate_level(level)
        safe = self._clamp_bounds(bounds)
        span = self.tile_size * (1 << level)
        max_column = max(0, (self.width - 1) // span)
        max_row = max(0, (self.height - 1) // span)

        start_column = max(0, safe.left // span - margin)
        end_column = min(max_column, (safe.right - 1) // span + margin)
        start_row = max(0, safe.top // span - margin)
        end_row = min(max_row, (safe.bottom - 1) // span + margin)

        return [
            self.tile_key(level, column, row)
            for row in range(start_row, end_row + 1)
            for column in range(start_column, end_column + 1)
        ]

    def render_tile_qimage(self, key: TileKey) -> QImage:
        """Render one fixed pyramid tile.

        This method is intentionally QPixmap-free so it is safe to execute in a
        QThreadPool worker. QPixmap creation remains on the GUI thread.
        """
        if key.version != self._version:
            raise ValueError("stale tile key")

        level_image = self._level_images[key.level]
        left = key.column * self.tile_size
        top = key.row * self.tile_size
        if left >= level_image.width or top >= level_image.height:
            raise ValueError("tile is outside the current image bounds")

        width = min(self.tile_size, int(level_image.width) - left)
        height = min(self.tile_size, int(level_image.height) - top)
        image = self._to_rgba_uchar(
            level_image.crop(left, top, width, height)
        )
        return self._vips_to_qimage(image)

    def export_region(self, cell: PixelBounds) -> tuple[TiledImageSource, PixelBounds]:
        """Snapshot the original frame for preview and save, sharing lazy image data."""
        from copy import copy

        box = self._to_original_bounds(cell)
        dx, dy = ceil(box.width / 10), ceil(box.height / 10)
        frame = copy(self)
        frame._current_bounds = self._original_bounds
        return frame, frame._clamp_bounds(PixelBounds(
            box.left - dx, box.top - dy, box.right + dx, box.bottom + dy,
        ))

    def extract_region_preview(self, bounds: PixelBounds, max_side: int = 2048) -> QPixmap:
        return QPixmap.fromImage(self.extract_region_preview_qimage(bounds, max_side=max_side))

    def extract_region_preview_qimage(self, bounds: PixelBounds, max_side: int = 2048) -> QImage:
        safe = self._clamp_bounds(bounds)
        longest = max(safe.width, safe.height)
        scale = min(1.0, max_side / longest) if longest > 0 else 1.0
        target_width = max(1, round(safe.width * scale))
        target_height = max(1, round(safe.height * scale))
        image = self._render_region(safe, target_width=target_width, target_height=target_height)
        return self._vips_to_qimage(image)

    def save_region(self, bounds: PixelBounds, path: str, file_format: str) -> bool:
        safe = self._clamp_bounds(bounds)
        normalized = file_format.upper()
        if normalized == "PNG":
            original = self._to_original_bounds(safe)
            image = self._source.crop(original.left, original.top, original.width, original.height)
            if image.interpretation == "cmyk":
                image = image.colourspace("srgb")
            image.pngsave(str(path), bitdepth=16 if image.format == "ushort" else 8)
            return True

        image = self._render_region(safe)
        if normalized not in {"JPG", "JPEG", "PNG", "BMP"}:
            raise ValueError(f"unsupported image format: {file_format}")

        output = str(Path(path))
        if normalized in {"JPG", "JPEG"}:
            image.jpegsave(output, Q=95)
            return True


        # BMP is not a native libvips saver on every binary build. Prefer
        # ImageMagick-backed magicksave when available and fall back to Qt for
        # compatibility with the existing UI contract.
        try:
            image.magicksave(output, format="BMP")
            return True
        except (AttributeError, pyvips.Error):
            return self._vips_to_qimage(image).save(output, "BMP")

    def _render_region(
        self,
        bounds: PixelBounds,
        target_width: int | None = None,
        target_height: int | None = None,
        current_bounds: PixelBounds | None = None,
    ) -> pyvips.Image:
        current = current_bounds or self._current_bounds
        safe = self._clamp_bounds_for_size(bounds, current.width, current.height)
        original = PixelBounds(
            current.left + safe.left,
            current.top + safe.top,
            current.left + safe.right,
            current.top + safe.bottom,
        )
        region = self._source.crop(original.left, original.top, original.width, original.height)

        if target_width is not None and target_height is not None:
            if region.width != target_width or region.height != target_height:
                region = region.resize(
                    target_width / region.width,
                    vscale=target_height / region.height,
                    kernel="linear",
                )

        return self._to_rgba_uchar(region)

    def _rebuild_level_images(self) -> None:
        current = self._current_bounds
        base = self._source.crop(current.left, current.top, current.width, current.height)
        levels = [base]
        for level in range(1, self.max_level + 1):
            # Match the ceiling division used by tile_keys_for_bounds without shifting pixels.
            factor = 1 << level
            width = current.width + (-current.width % factor)
            height = current.height + (-current.height % factor)
            padded = base.embed(0, 0, width, height, extend="copy")
            levels.append(padded.resize(1.0 / factor, kernel="linear"))
        self._level_images = levels

    @staticmethod
    def _to_rgba_uchar(image: pyvips.Image) -> pyvips.Image:
        try:
            image = image.colourspace("srgb")
        except pyvips.Error:
            # Some unusual local files do not carry a convertible colourspace.
            # Keep their first displayable bands instead of rejecting the file.
            if image.bands > 4:
                image = image.extract_band(0, n=4)

        if image.format != "uchar":
            shift = image.format in {"ushort", "uint", "ulong", "char", "short", "int"}
            image = image.cast("uchar", shift=shift)

        if image.bands == 1:
            gray = image.extract_band(0)
            image = gray.bandjoin([gray, gray, 255])
        elif image.bands == 2:
            gray = image.extract_band(0)
            alpha = image.extract_band(1)
            image = gray.bandjoin([gray, gray, alpha])
        elif image.bands == 3:
            image = image.bandjoin(255)
        elif image.bands > 4:
            image = image.extract_band(0, n=4)

        return image

    @staticmethod
    def _vips_to_qimage(image: pyvips.Image) -> QImage:
        if image.bands != 4:
            raise ValueError(f"expected RGBA image, got {image.bands} bands")
        memory = image.write_to_memory()
        return QImage(
            memory,
            int(image.width),
            int(image.height),
            int(image.width) * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()

    def _clamp_bounds(self, bounds: PixelBounds) -> PixelBounds:
        return self._clamp_bounds_for_size(bounds, self.width, self.height)

    @staticmethod
    def _clamp_bounds_for_size(bounds: PixelBounds, width: int, height: int) -> PixelBounds:
        if width <= 0 or height <= 0:
            raise ValueError("image dimensions must be positive")
        left, top = max(0, bounds.left), max(0, bounds.top)
        right, bottom = min(width, bounds.right), min(height, bounds.bottom)
        if left >= right or top >= bottom:
            raise ValueError("Region does not contain any image pixels")
        return PixelBounds(left, top, right, bottom)

    def _to_original_bounds(self, bounds: PixelBounds) -> PixelBounds:
        safe = self._clamp_bounds(bounds)
        return PixelBounds(
            left=self._current_bounds.left + safe.left,
            top=self._current_bounds.top + safe.top,
            right=self._current_bounds.left + safe.right,
            bottom=self._current_bounds.top + safe.bottom,
        )

    def _validate_level(self, level: int) -> None:
        if not (0 <= level <= self.max_level):
            raise ValueError(f"level must be between 0 and {self.max_level}")