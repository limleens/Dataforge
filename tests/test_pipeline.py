"""Exercise the pipeline with small, synthetic datasets."""

import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from shutil import copyfile

import pytest
from PIL import Image

from src import reporting
from src.deduplication import hash_file


@pytest.fixture
def image_path(tmp_path: Path) -> Path:
    """Create a valid RGB PNG at the default resolution threshold."""
    path = tmp_path / "image.PNG"
    with Image.new("RGB", (64, 80), "blue") as image:
        image.save(path)
    return path


def test_valid_image(image_path: Path) -> None:
    report = reporting.analyze_dataset(image_path.parent)
    (image,) = report.images
    assert image.filename == image_path.name
    assert (image.width, image.height, image.pixel_count) == (64, 80, 5120)
    assert (image.format, image.colour_mode) == ("PNG", "RGB")
    assert image.issues == []
    assert image.file_size_bytes == report.total_storage_bytes == image_path.stat().st_size
    assert image.sha256 == sha256(image_path.read_bytes()).hexdigest()
    assert report.formats == {"PNG": 1}
    assert report.image_count == report.candidate_count == 1
    assert report.failed_file_count == 0


def test_corrupt_image_does_not_stop_ingestion(image_path: Path) -> None:
    damaged = image_path.with_name("damaged.png")
    damaged.write_bytes(image_path.read_bytes()[:50])
    report = reporting.analyze_dataset(image_path.parent)
    assert report.image_count == 1
    assert report.candidate_count == 2
    assert report.failed_file_count == 1
    assert report.failed_files[0].filename == damaged.name


def test_unsupported_image(tmp_path: Path) -> None:
    (tmp_path / "image.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    report = reporting.analyze_dataset(tmp_path)
    assert report.image_count == 0
    assert report.failed_files[0].reason == "corrupt_or_unsupported"


def test_missing_file_after_discovery(
    image_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = image_path.with_name("missing.png")
    monkeypatch.setattr(reporting, "scan_images", lambda directory: [missing, image_path])
    report = reporting.analyze_dataset(image_path.parent)
    assert report.image_count == 1
    assert report.failed_file_count == 1
    assert report.failed_files[0].filename == missing.name
    assert report.failed_files[0].reason == "missing_file"


def test_empty_dataset(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("Dataset notes")
    (tmp_path / "folder.png").mkdir()
    report = reporting.analyze_dataset(tmp_path)
    assert report.candidate_count == report.image_count == report.failed_file_count == 0
    assert report.duplicate_count == report.total_storage_bytes == 0
    assert report.formats == report.quality_issue_counts == {}
    assert report.images == report.failed_files == []


def test_missing_directory_is_a_scan_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        reporting.analyze_dataset(tmp_path / "missing")


def test_mixed_batch_counts_only_distinct_content_for_similarity(tmp_path: Path) -> None:
    from evaluate_phash import pattern

    original = pattern(13)
    original.save(tmp_path / "a.png")
    copyfile(tmp_path / "a.png", tmp_path / "b.png")
    (tmp_path / "c.png").write_bytes(b"corrupt")
    original.save(tmp_path / "d.bmp")

    report = reporting.analyze_dataset(tmp_path)
    assert (report.candidate_count, report.image_count, report.failed_file_count) == (4, 3, 1)
    assert report.failed_files[0].filename == "c.png"
    assert [image.duplicate for image in report.images] == [False, True, False]
    assert report.duplicate_count == report.near_duplicate_count == 1
    assert report.formats == {"PNG": 2, "BMP": 1}


@pytest.mark.parametrize("size", [(31, 64), (64, 31)])
def test_low_resolution(tmp_path: Path, size: tuple[int, int]) -> None:
    with Image.new("L", size) as image:
        image.save(tmp_path / "small.png")
    report = reporting.analyze_dataset(tmp_path, min_resolution=32)
    assert report.images[0].issues == ["low_resolution"]
    assert report.quality_issue_counts == {"low_resolution": 1}


def test_duplicate_files(image_path: Path) -> None:
    copyfile(image_path, image_path.with_name("second.png"))
    with Image.new("RGB", (64, 80), "red") as image:
        image.save(image_path.with_name("third.png"))
    report = reporting.analyze_dataset(image_path.parent)
    first, second, third = report.images
    assert first.sha256 == second.sha256 != third.sha256
    assert [image.duplicate for image in report.images] == [False, True, False]
    assert report.image_count == 3
    assert report.duplicate_count == 1
    assert report.total_storage_bytes == 2 * first.file_size_bytes + third.file_size_bytes


def test_hash_across_chunk_boundaries(tmp_path: Path) -> None:
    path = tmp_path / "bytes"
    payload = b"a" * (1024 * 1024) + b"tail"
    path.write_bytes(payload)
    assert hash_file(path) == sha256(payload).hexdigest()


def test_cli_exports_json(image_path: Path) -> None:
    entry_point = Path(__file__).resolve().parents[1] / "main.py"
    destination = image_path.with_name("report.json")
    completed = subprocess.run(
        [sys.executable, str(entry_point), str(image_path.parent),
         "--min-resolution", "65", "--output", str(destination)],
        capture_output=True, text=True, check=True,
    )
    assert "Processed 1 images, 0 failed" in completed.stdout
    report = json.loads(destination.read_text(encoding="utf-8"))
    assert report["image_count"] == 1
    assert report["min_resolution"] == 65
    assert report["images"][0]["issues"] == ["low_resolution"]
