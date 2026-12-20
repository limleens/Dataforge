# DataForge

[![CI](https://github.com/limleens/dataforge_v1/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/limleens/dataforge_v1/actions/workflows/ci.yml)

DataForge scans a local image dataset and produces a JSON quality report with
decoded image metadata, exact and near-duplicate detection, low-resolution images, and file failures.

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

## Optional PostgreSQL persistence

Without `--dataset-name`, the CLI writes JSON without connecting to PostgreSQL.
For database storage, install Docker Compose and configure a local, git-ignored
`.env` with `POSTGRES_HOST=127.0.0.1`, `POSTGRES_PORT=5433`, and your own
`POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. Reuse the original
settings for an existing volume. Compose maps the host port to container port 5432.

Start PostgreSQL and wait for the connection check to succeed. Apply the schema
once to the intended DataForge database before saving reports.

```powershell
docker compose up -d postgres
.\.venv\Scripts\python.exe -m src.database
Get-Content -Raw sql/schema.sql | docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
.\.venv\Scripts\python.exe main.py "C:\path\to\dataset" --dataset-name photos --output report.json
```

`src.persistence.save_report(report, dataset_name)` returns the new run ID.
Each save reuses the uniquely named dataset and appends an ingestion run with
its summary, images, quality issues and failures in one transaction. Images
are keyed by run and filename so identical hashes remain separate observations.
If a database write fails, PostgreSQL rolls back the run and the CLI exits
with a nonzero status. The JSON file written before the save remains available.

## MinIO image uploads

For a fresh database use the schema above. For an existing Phase 2 database,
apply this repeatable migration **before** running the updated API or saving
CLI reports. Existing rows keep null `bucket` and `object_key` values.

```powershell
Get-Content -Raw sql/001_image_storage.sql | docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Set `MINIO_ROOT_USER` and `MINIO_ROOT_PASSWORD` to distinct random secrets
in the local ignored `.env`. Set `MINIO_ENDPOINT=http://127.0.0.1:9000` and
`MINIO_BUCKET=dataforge-images`. To change ports, set `MINIO_PORT` and update
the endpoint to match. Use a dedicated private bucket without a bucket policy.
The first valid upload creates it if needed. The API refuses buckets with
an existing policy. Keep the local development credentials out of source control.

```powershell
docker compose up -d --build minio
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:9000/minio/health/ready
```

The first build compiles a pinned upstream MinIO release and needs network
access to Docker Hub and Go modules. Allow time for compilation. MinIO stores
objects in the `minio_data` volume. The CLI and GET routes do not need MinIO.

After starting FastAPI, send a multipart request with one `dataset_name`
and repeated `files` fields. Replace the example paths with local images.

```powershell
curl.exe -F "dataset_name=photos" -F "files=@C:\images\a.png" -F "files=@C:\images\b.jpg" http://127.0.0.1:8000/datasets/upload
```

`POST /datasets/upload` returns 201 with `run_id` and `image_count`.
Send a Content-Length header (411 otherwise). Limits are 10 files, 5 MiB each,
51 MiB total including multipart framing, and 16 million first-frame pixels per
image (413). Multipart files may spool to temporary disk before individual
checks. Invalid images or repeated filenames reject the entire batch (422).
The API verifies image contents through the ingestion engine, retains original
names as metadata, and generates random keys with conditional writes.
Identical bytes under distinct names are retained and flagged in upload order.

Uploads run synchronously. Storage or database failures return 503. PostgreSQL
commits a run in one transaction after object writes. The API attempts to delete
each acknowledged new object on failure. Crashes, lost write acknowledgments or
failed cleanup can leave orphaned objects. An uncertain database commit can
also leave rows pointing at deleted objects. Compare bucket keys with the
images table before manual cleanup. Retrying a request may create another run.

## FastAPI backend

Install the requirements and complete the PostgreSQL setup above, including
`sql/schema.sql`. The API reads reports saved by the CLI with `--dataset-name`.
From the repository root, start the local server in PowerShell.

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

Open [the interactive API docs](http://127.0.0.1:8000/docs) or use another
PowerShell window to explore the first dataset with a saved run.

```powershell
$base = "http://127.0.0.1:8000"
Invoke-RestMethod "$base/health"
$datasets = Invoke-RestMethod "$base/datasets?limit=10&offset=0"
$runs = Invoke-RestMethod "$base/datasets/$($datasets[0].id)/runs"
$run = $runs[0].id
Invoke-RestMethod "$base/runs/$run/report"
Invoke-RestMethod "$base/runs/$run/images?format=png&duplicate=false&issue=low_resolution"
Invoke-RestMethod "$base/runs/$run/failures"
```

| GET route | Response |
| --- | --- |
| `/health` | Checks PostgreSQL connectivity with `SELECT 1` |
| `/datasets` | Datasets ordered by ascending ID |
| `/datasets/{dataset_id}/runs` | Newest runs first, then descending ID for ties |
| `/runs/{run_id}/report` | Summary counts, formats, storage bytes and resolution threshold |
| `/runs/{run_id}/images` | Image metadata and all quality issues, ordered by filename |
| `/runs/{run_id}/failures` | Filenames and failure reasons, ordered by filename |

List routes return JSON arrays. Use `limit` (1–100, default 50) and `offset`
(default 0). Image filters combine with AND. Format is case-insensitive,
`duplicate` accepts true or false, and `issue` matches an exact issue code.
An empty page returns 200 with `[]`. Missing datasets or runs return 404,
invalid parameters return 422, and database connection failures return 503.

Keep the service on localhost. It has no authentication and exposes dataset
names, filenames and hashes. Local directory paths and raw failure messages
are omitted. Health checks do not verify that the schema has been applied.

## Continuous integration

[CI workflow and run history](https://github.com/limleens/dataforge_v1/actions/workflows/ci.yml)

GitHub Actions runs `.github/workflows/ci.yml` on pushes and pull requests.
One Ubuntu runner checks out the submitted code with read-only permissions,
sets up Python 3.13, and caches pip downloads using both requirements files.
It installs dependencies on every run, checks Python with Ruff, runs unit
tests, then runs integration tests. A failed step fails the job and stops
later steps. The job times out after 30 minutes. It does not deploy anything.

### Run the same checks locally

Use PowerShell from the repository root. Create the virtual environment only
if you do not already have one. Docker Desktop with Linux containers and
Compose v2 is required only for the integration step.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -m "not integration" -q
docker compose version
.\.venv\Scripts\python.exe -m pytest -m integration -q
```

Plain `python -m pytest` defaults to service-free tests. Pytest labels tests
that use the `db` fixture, including indirect dependencies, as integration
tests. The two commands above select complementary groups. A deselected
test belongs to the other group. To run both groups in one invocation, use
`python -m pytest -m "integration or not integration" -q`.

Tests disable .env loading and remove inherited PostgreSQL and MinIO settings
from the pytest process. No development services, credentials, test flags
or manual schema setup are needed. The integration fixture starts a unique
Compose project using `compose.test.yaml`. PostgreSQL 17 and MinIO use
random loopback ports, generated passwords and memory-backed data directories.
The first run builds the existing MinIO Dockerfile and requires network access.
Compose waits for PostgreSQL readiness, then pytest polls MinIO's readiness
endpoint. Startup failures fail the tests.

Each database test gets its own database initialized from `sql/schema.sql`.
The real storage test uses a temporary private bucket. Teardown removes the
test project, including on ordinary test failures. A forced stop can interrupt
cleanup. Celery tests simulate dispatch and use in-process task execution, so
CI does not start Redis or a separate worker. A live broker and worker are
covered by the manual Phase 7 example below.

### Inspect a failed check

Open **Actions → CI** in GitHub, select the run for your commit, open the
**tests** job and expand the first red step. On a pull request you can also
open **Checks**. For Ruff errors, inspect the reported path, line and rule.
For pytest failures, find the failing test name and traceback. For setup
errors, inspect the Compose build and readiness output. Reproduce the failed
step locally, then push the fix. Use **Re-run failed jobs** for a transient
runner or download failure. The badge shows the latest main-branch result
once the workflow has run on GitHub.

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
are not fully decoded. Exact duplicate detection compares file bytes, so re-encoded
copies of the same image can have different hashes. The pipeline runs serially,
holds results and digests in memory, and assumes files stay unchanged during the
scan. Keep dataset files and the report destination separate.

## Phase 7 background ingestion

The CLI and synchronous upload route still work without Redis. The new route
uses one Celery task per run. PostgreSQL is the source of progress and results.

```mermaid
flowchart LR
    Client -->|multipart| API[FastAPI]
    API -->|1. private objects| M[MinIO]
    API -->|2. commit run and ordered inputs| P[PostgreSQL]
    API -->|3. run ID| R[Redis]
    R --> W[Celery worker]
    W -->|read inputs and checkpoint results| P
    W -->|download| M
    Client -->|poll status| API
```

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> processing
    queued --> failed: dispatch failure
    processing --> processing: resume checkpoint
    processing --> completed
    processing --> completed_with_errors: file failures
    processing --> failed: permanent error or retry exhaustion
    failed --> queued: manual recovery
```

### Start on Windows with Docker Desktop and Linux containers

From the repository root, use the virtual environment and local .env described
above. Keep existing secrets. For a new installation fill in the blank settings
in .env.example after copying it to .env. The local defaults are
`CELERY_BROKER_URL=redis://127.0.0.1:6379/0`, `REDIS_PORT=6379` and
`CELERY_TASK_DEFAULT_QUEUE=dataforge`. If changing the host port, update the
local broker URL too. The worker uses postgres:5432, minio:9000 and redis:6379
on the Compose network. Keep the API and worker on the same database, bucket
and queue. Use a separate queue for each environment.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d postgres minio redis
.\.venv\Scripts\python.exe -m src.database
# Fresh database only
Get-Content -Raw sql/schema.sql | docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
# Existing database instead (001 is safe to repeat)
Get-Content -Raw sql/001_image_storage.sql | docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
Get-Content -Raw sql/002_async.sql | docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose up -d --build worker
docker compose exec worker celery -A src.tasks:app inspect ping
.\.venv\Scripts\python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

Wait for PostgreSQL to accept connections before applying SQL. Migration 002
backfills historical runs using creation time for both timestamps. Schedule
a maintenance window for large databases because the stored generated count
can rewrite the runs table. Rebuild the worker after changing Python code.

### Submit and inspect a run

```powershell
$base = "http://127.0.0.1:8000"
$result = curl.exe -sS -F "dataset_name=demo" -F "files=@a.png" -F "files=@b.jpg" "$base/datasets/upload/async" | ConvertFrom-Json
$id = $result.run_id
Invoke-RestMethod "$base/runs/$id/status"
Invoke-RestMethod "$base/runs/$id/report"
Invoke-RestMethod "$base/runs/$id/failures"
```

POST returns 202 with run_id after publication. The synchronous upload count,
byte and filename checks apply before storage. The worker checks pixels and
decodes first frames. Corruption, missing keys and pixel violations count as
file failures. Even if every file fails validation, the run finishes as
completed_with_errors. Poll GET /runs/{run_id}/status for processed_count,
candidate_count, image_count, failed_file_count, timestamps and error_code.
Reports may be partial until the run finishes.

### Recovery and testing

Each file and its counters commit together. Session advisory locks serialize
deliveries and unique keys guard file results. Late acknowledgements and
worker-loss rejection allow redelivery. Redis visibility timeout is 15 minutes.
Transient task failures retry after 2, 4 and 8 seconds. A broker submission
failure returns 503 with detail.run_id and attempts to mark the run failed.
If publication was uncertain, check status before resubmitting. For a failed
or stranded run, restore connectivity and run the following with its ID.

```powershell
.\.venv\Scripts\python.exe -m src.resume 123
```

There is no atomic commit across storage, PostgreSQL and Redis. Process death
between commit and publication, lost retry messages or an unavailable database
during a failure update can require manual recovery. No periodic sweeper runs.
Raw inputs including corrupt files remain private for recovery and need a
retention policy. Local Redis has no authentication. Keep ports on localhost.
The health route checks only PostgreSQL.

See [Continuous integration](#continuous-integration) for isolated test commands.

Async tests use disposable databases, simulated object storage and local task
execution with mocked dispatch. The separate MinIO test uses a disposable
bucket. Use the upload example above to exercise real Redis and the Linux worker.

## Phase 8 perceptual similarity review

Use the existing CLI, synchronous upload or asynchronous upload. Each decoded
first frame gets a 64-bit ImageHash pHash stored as 16 lowercase hex digits.
SHA-256 still identifies byte-for-byte copies. Only the first occurrence of
each SHA-256 digest participates in similarity comparisons. A distance of
zero can therefore represent distinct files with identical perceptual hashes.
No files are removed or merged.

### Upgrade from Phase 7

Finish active runs before upgrading. From the project root with PostgreSQL
running, apply the following in PowerShell. New databases initialized from
the current schema.sql already include migration 003.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Get-Content -Raw sql/003_phash.sql | docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker compose up -d --no-deps --build worker
.\.venv\Scripts\python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

The repeatable migration assigns numeric IDs without changing the existing
primary key. Plan for a table lock and index creation on large databases.
Historical hashes and thresholds remain null. A zero pair count on an old
run means no stored results. Ingest the files again for a new comparison.

Set `PHASH_MAX_DISTANCE=5` in .env to use the default inclusive threshold.
Valid values range from 0 through 64. Restart the API after changes. Queued
runs use the threshold captured at submission, including on redelivery.
The worker writes each image, its pairs and progress in one checkpoint.
Composite foreign keys keep both images in the run. Ordered IDs and a unique
pair key prevent self-matches and repeated or reversed pairs.

### Review candidates

JSON and GET /runs/{run_id}/report include `phash_threshold` and
`near_duplicate_count` (unordered pairs, not individual files). The images
endpoint exposes `id` and `phash`. Fetch candidates ordered by increasing
distance and then image IDs with the standard limit and offset parameters.

```powershell
$run = 1  # replace with a newly processed run
Invoke-RestMethod "http://127.0.0.1:8000/runs/$run/near-duplicates?limit=25&offset=0"
```

Each result includes image_id_a, image_id_b, filename_a, filename_b, distance
and method (phash). Similarity is a review signal. Low-detail images, subtle
edits and colour changes can collide. Crops and rotation may evade detection.

### Cost and evaluation

For U distinct SHA-256 digests, each representative is compared to at most
the preceding 128 representatives in filename order for CLI scans or submission
order for uploads. All pairs are checked up to 129 representatives. Beyond
that, distant matches can be missed and ordering affects recall. Comparison
work is O(U min(U, 128)) with O(128) matcher memory. The CLI retains its
full report and persistence loads representative IDs and hashes. Storing
matches can require up to 128 rows per new representative.

```powershell
.\.venv\Scripts\python.exe -m evaluate_phash
```

The script generates 40 seeded patterns and 200 labelled comparisons.
Resizing, JPEG compression and BMP conversion are positives. Unrelated
patterns and patterns with an added black marker are negatives. Exact file
copies are tested separately. Precision, recall and F1 use all 200 pairs at
each threshold. Decode and hash time is measured once, separately from
comparison time. These timings exclude generation, storage and network I/O.
The benchmark measures the threshold decision on supplied pairs and does
not measure recall lost to the window. Validate on labelled examples from
your own datasets before choosing a production threshold.
