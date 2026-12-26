# Run DataForge

Start with the local tests below. The [reference guide](REFERENCE.md) covers command-line scans, API examples and recovery.

## Quick check without Docker
In PowerShell with Python 3.12, from the DataForge folder run

    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    .\.venv\Scripts\python.exe -m pytest -q
    .\.venv\Scripts\python.exe evaluate_phash.py

## Fresh demo using Docker Desktop

Stop any competing local demo on the same ports first. Set up a new folder and Compose project. In the first terminal run

    .\.venv\Scripts\python.exe init_demo.py
    docker compose -p forgepreview up -d --build postgres redis minio worker
    docker compose -p forgepreview exec postgres pg_isready -U dataforge -d dataforge

Once PostgreSQL accepts connections, run

    Get-Content -Raw sql/schema.sql | docker compose -p forgepreview exec -T postgres psql -U dataforge -d dataforge -v ON_ERROR_STOP=1
    .\.venv\Scripts\python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000

In the second terminal run

    .\.venv\Scripts\python.exe demo_catalog.py

Expect the red query to return c.png ahead of b.png. Each run creates a fresh dataset run. If needed, inspect logs with `docker compose -p forgepreview logs worker`. Use `docker compose -p forgepreview stop` afterwards. The demo uses local keys generated in .env. Keep them private.

## Upgrade a database that already has migration 003

The provided Compose files now use a PostgreSQL 17 image with pgvector. Back up your original database and MinIO data first. On the running original project, for example, use the following with your actual username and database.

    docker compose exec postgres pg_dump -U dataforge -d dataforge -Fc -f /tmp/forge.dump
    docker compose cp postgres:/tmp/forge.dump ./forge.dump

Keep the dump outside Git and verify a restore in an isolated project before switching images. Keep the original Compose project name, data volume and credentials. Do not use down -v. Pause API and worker writes, reinstall requirements and start the pgvector-enabled PostgreSQL service. Use the same Compose project for every command below.

- Fresh installations use only `sql/schema.sql`.
- After migration 003, apply 004 and 005 in order.
- If either previous 004 was already applied (or both were applied), run only 005.

    .\.venv\Scripts\python.exe -m pip install -r requirements.txt

For databases at 003 only, create the canonical embedding table first.

    Get-Content -Raw sql/004_image_embeddings.sql | docker compose exec -T postgres sh -ec 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
    if ($LASTEXITCODE -ne 0) { throw 'Migration 004 failed' }

For all upgrades, finish with migration 005.

    Get-Content -Raw sql/005_catalog.sql | docker compose exec -T postgres sh -ec 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
    if ($LASTEXITCODE -ne 0) { throw 'Migration 005 failed' }
    docker compose up -d --no-deps --build worker

The catalog and the Python embedding helpers share `image_embeddings`, keyed by image ID, model name and model version. Migration 005 renames the imported `embeddings` table and its columns if it is the only vector table. If both tables exist, the migration takes exclusive locks, copies missing rows with their timestamps and retains the original imported table as `embeddings_legacy`. Matching keys with identical vectors keep the Phase 9A timestamp. Different vectors for one key, blank model labels or an archive name collision stop the transaction. Inspect the source rows and resolve the discrepancy before retrying. Do not start an old worker against the upgraded schema. Existing snapshots and access logs are preserved.

Add two different long random keys named DF_EDITOR_KEY and DF_READER_KEY to .env before restarting the API. With neither key set, the existing local open mode remains enabled and access logging is off. With either set, both must be valid. Use the X-API-Key header on all requests including health checks. Roles are shared across datasets. An editor can submit jobs and publish snapshots. A reader can only read. Logs record roles and routes, with no per-person attribution or tamper protection. Keep this private and local.

## API walkthrough

1. Upload images or use an existing completed MinIO-backed run. The API caps uploads at ten files.
2. POST /runs/{run_id}/index queues a Celery task. A 202 means accepted. The worker verifies SHA-256, stores each vector and skips existing rows for that model revision on retry. Check worker logs on failure. Re-submit the job to resume.
3. GET /runs/{run_id}/images returns image IDs. GET /runs/{run_id}/similar/{image_id}?k=5 ranks indexed neighbours in the same run, excluding the source. Partial results can appear during indexing.
4. POST /runs/{run_id}/publish saves one manifest per completed run. Read it at GET /versions/{run_id}. Versions preserve hashes and object references. Reproducing the bytes requires retention of the underlying objects.

## What was measured

27 service-free and 23 integration tests passed using local PostgreSQL 16.2 with pgvector, Moto S3 emulation and in-process Celery where needed. The HTTP demo also passed with these substitutes. The original integration fixtures use Docker. Docker Compose, MinIO, live Redis dispatch and optional CLIP were not verified in this environment.

At a Hamming distance of 5 or less, the detector flagged all 120 duplicate pairs and 8 of the 80 unrelated pairs. This is 93.75% precision and 100% recall on 200 synthetic pairs only. See results.txt for the sweep. The SQL timing in the catalog test is a tiny smoke measurement.

## Optional semantic encoder

Default search uses a 512-bin RGB histogram and exact cosine distance. Similar colours can describe completely different objects. For an experimental semantic alternative, pin CLIP_REVISION in .env to a reviewed 40-character model commit for openai/clip-vit-base-patch32, then build and start the worker using the same Compose project as your API.

    docker compose -p forgepreview build --build-arg WITH_CLIP=1 worker
    docker compose -p forgepreview up -d --no-build --force-recreate worker

Restart the API and re-index. The worker needs internet access for weights and sufficient memory for each process. Old vectors stay separate. For small machines use one worker process. No CLIP performance or quality claims are made.
