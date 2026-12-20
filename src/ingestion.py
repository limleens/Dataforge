"""Discover candidate files and decode image metadata."""

from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from src.perceptual import perceptual_hash

# Include these even when no installed Pillow decoder registers them.
EXTRA_IMAGE_EXTENSIONS = {".avif", ".heic", ".heif", ".jxl", ".raw", ".svg"}


@dataclass(frozen=True)
class ImageMetadata:
    """Properties of the decoded image and its source file."""

    filename: str
    width: int
    height: int
    format: str
    colour_mode: str
    file_size_bytes: int
    pixel_count: int
    phash: str


def scan_images(directory: Path) -> list[Path]:
    """Return top-level image candidates in deterministic filename order."""
    extensions = Image.registered_extensions().keys() | EXTRA_IMAGE_EXTENSIONS
    return sorted(
        (path for path in directory.iterdir()
         if path.suffix.lower() in extensions and not path.is_dir()),
        key=lambda path: path.name,
    )


class PixelLimitExceeded(Exception):
    """An upload exceeds the configured first-frame pixel budget."""


def read_image(path: Path, *, max_pixels: int | None = None) -> ImageMetadata:
    """Verify the file and fully decode its first frame."""
    with path.open("rb") as source:
        file_size = path.stat().st_size
        with Image.open(source) as image:
            if max_pixels is not None and image.width * image.height > max_pixels:
                raise PixelLimitExceeded
            image.verify()
        source.seek(0)
        with Image.open(source) as image:
            image.load()
            width, height = image.size
            return ImageMetadata(
                filename=path.name,
                width=width,
                height=height,
                format=image.format or "UNKNOWN",
                colour_mode=image.mode,
                file_size_bytes=file_size,
                pixel_count=width * height,
                phash=perceptual_hash(image),
            )
