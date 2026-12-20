"""Run dataset checks and export a structured report."""

import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from src.deduplication import hash_file, is_duplicate
from src.ingestion import ImageMetadata, read_image, scan_images
from src.perceptual import matches, threshold
from src.validation import quality_issues


@dataclass(frozen=True)
class ImageResult(ImageMetadata):
    """Metadata and quality findings for one successfully processed file."""

    sha256: str
    duplicate: bool
    issues: list[str]


@dataclass(frozen=True)
class FileFailure:
    """A candidate that could not be processed."""

    filename: str
    reason: str
    message: str


@dataclass(frozen=True)
class DatasetReport:
    """Dataset summary and per-file results."""

    dataset_directory: str
    min_resolution: int
    candidate_count: int
    image_count: int
    formats: dict[str, int]
    total_storage_bytes: int
    duplicate_count: int
    quality_issue_counts: dict[str, int]
    failed_file_count: int
    images: list[ImageResult]
    failed_files: list[FileFailure]
    phash_threshold: int
    near_duplicate_count: int


def analyze_dataset(directory: Path, min_resolution: int = 64, *,
                    max_pixels: int | None = None) -> DatasetReport:
    """Process each candidate independently and aggregate its results."""
    if min_resolution < 1:
        raise ValueError("Minimum resolution must be at least 1 pixel.")
    candidates = scan_images(directory)
    seen: set[str] = set()
    images: list[ImageResult] = []
    failures: list[FileFailure] = []

    for path in candidates:
        try:
            metadata = read_image(path, max_pixels=max_pixels)
            digest = hash_file(path)
        except FileNotFoundError as error:
            failures.append(FileFailure(path.name, "missing_file", str(error)))
        except UnidentifiedImageError as error:
            failures.append(FileFailure(path.name, "corrupt_or_unsupported", str(error)))
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as error:
            failures.append(FileFailure(path.name, "unreadable_image", str(error)))
        else:
            images.append(ImageResult(
                **asdict(metadata),
                sha256=digest,
                duplicate=is_duplicate(digest, seen),
                issues=quality_issues(metadata, min_resolution),
            ))

    maximum = threshold()
    representatives = ((i, img.phash) for i, img in enumerate(images) if not img.duplicate)
    return DatasetReport(
        phash_threshold=maximum,
        near_duplicate_count=sum(1 for _ in matches(representatives, maximum)),
        dataset_directory=str(directory.resolve()),
        min_resolution=min_resolution,
        candidate_count=len(candidates),
        image_count=len(images),
        formats=dict(Counter(image.format for image in images)),
        total_storage_bytes=sum(image.file_size_bytes for image in images),
        duplicate_count=sum(image.duplicate for image in images),
        quality_issue_counts=dict(Counter(issue for image in images for issue in image.issues)),
        failed_file_count=len(failures),
        images=images,
        failed_files=failures,
    )


def write_report(report: DatasetReport, destination: Path) -> None:
    """Write the report as indented UTF-8 JSON."""
    with destination.open("w", encoding="utf-8") as output:
        json.dump(asdict(report), output, ensure_ascii=False, indent=2)
        output.write("\n")
