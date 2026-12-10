"""Command-line entry point for DataForge Phase 1."""

import argparse
from pathlib import Path

from src.reporting import analyze_dataset, write_report


def main(argv: list[str] | None = None) -> int:
    """Analyze a local directory and write its JSON quality report."""
    parser = argparse.ArgumentParser(description="Analyze a local image dataset.")
    parser.add_argument("dataset_directory", type=Path)
    parser.add_argument("--min-resolution", type=int, default=64, metavar="PIXELS")
    parser.add_argument("--output", type=Path, default=Path("quality_report.json"))
    args = parser.parse_args(argv)
    if args.output.suffix.lower() != ".json":
        parser.error("--output must name a .json file")

    try:
        report = analyze_dataset(args.dataset_directory, args.min_resolution)
        write_report(report, args.output)
    except (OSError, ValueError) as error:
        parser.exit(2, f"DataForge: {error}\n")

    print(f"Processed {report.image_count} images, {report.failed_file_count} failed. "
          f"Report written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
