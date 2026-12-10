# DataForge Phase 1

DataForge scans a local image dataset and produces a JSON quality report with
decoded image metadata, exact duplicates, low-resolution images, and file failures.

## Setup and execution

Use Python 3.10 or newer and install the dependencies in a virtual environment.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py "C:\path\to\dataset"
.\.venv\Scripts\python.exe main.py "C:\path\to\dataset" --min-resolution 128 --output report.json
.\.venv\Scripts\python.exe -m pytest
```

On macOS or Linux, use `.venv/bin/python` for the virtual environment commands.

The CLI defaults to `quality_report.json` in the working directory. The minimum
resolution defaults to 64 pixels, and a file is flagged if either dimension is
smaller than the threshold. The CLI exits successfully after writing a report,
including when individual files fail. Directory scan and report write errors
result in a nonzero exit status.

## Architecture and report

- `src/ingestion.py` scans one directory in filename order using extensions
  registered by Pillow plus selected image extensions such as SVG and HEIC.
  It verifies each candidate and decodes its first frame to get dimensions,
  format, colour mode, file size, and pixel count.
- `src/validation.py` checks the minimum resolution.
- `src/deduplication.py` hashes source bytes in 1 MiB chunks and tracks seen
  digests in a set. Every successful file after the first with the same digest
  is marked as a duplicate.
- `src/reporting.py` records per-file results and failures, aggregates counts,
  and writes UTF-8 JSON. Image count, storage bytes, format counts, and quality
  counts include all successfully processed files, including duplicates.
  Candidate count includes failures. The `images` and `failed_files` arrays
  carry the underlying records.
- `main.py` provides the CLI. Tests generate fixtures with Pillow.

## Limitations

Scanning is nonrecursive and extension-based. Format support depends on the
installed Pillow decoders. Pillow can return the same identification error for
corrupt and unsupported content, which the report labels
`corrupt_or_unsupported`. Verification coverage varies by format and later frames
are not fully decoded. Duplicate detection compares file bytes, so re-encoded
copies of the same image can have different hashes. The pipeline runs serially,
holds results and digests in memory, and assumes files stay unchanged during the
scan. Keep dataset files and the report destination separate.
