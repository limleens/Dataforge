"""Command-line entry point for DataForge."""

import argparse
from pathlib import Path

from src.reporting import analyze_dataset, write_report


def main(argv: list[str] | None = None) -> int:
    """Analyze a local directory and write its JSON quality report."""
    parser = argparse.ArgumentParser(description="Analyze a local image dataset.")
    parser.add_argument("dataset_directory", type=Path)
    parser.add_argument("--dataset-name", help="Also save this run to PostgreSQL")
    parser.add_argument("--min-resolution", type=int, default=64, metavar="PIXELS")
    parser.add_argument("--output", type=Path, default=Path("quality_report.json"))
    args = parser.parse_args(argv)
    if args.dataset_name is not None and not args.dataset_name.strip():
        parser.error("--dataset-name cannot be blank")
    if args.output.suffix.lower() != ".json":
        parser.error("--output must name a .json file")

    try:
        report = analyze_dataset(args.dataset_directory, args.min_resolution)
        write_report(report, args.output)
    except (OSError, ValueError) as error:
        parser.exit(2, f"DataForge: {error}\n")

    if args.dataset_name is not None:
        import psycopg
        from src.persistence import save_report

        try:
            run_id = save_report(report, args.dataset_name)
        except (psycopg.Error, KeyError, ValueError) as error:
            parser.exit(2, f"DataForge: Database save failed ({type(error).__name__}). "
                           f"JSON report written to {args.output}\n")
        print(f"Saved ingestion run {run_id}.")

    print(f"Processed {report.image_count} images, {report.failed_file_count} failed. "
          f"Report written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
