"""Image quality rules."""

from src.ingestion import ImageMetadata


def quality_issues(image: ImageMetadata, min_resolution: int) -> list[str]:
    """Flag an image if either dimension falls below the minimum."""
    if min(image.width, image.height) < min_resolution:
        return ["low_resolution"]
    return []
