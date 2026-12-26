"""HTTP access to persisted DataForge reports."""

from contextlib import contextmanager
from typing import Annotated

import psycopg
from fastapi import FastAPI, HTTPException, Path, Query
from psycopg.rows import dict_row

from src.api_models import Dataset, Failure, Health, Image, NearDuplicate, Report, Run, RunStatus
from src.database import get_connection
from src.governance import guard, router as catalog_router
from src.uploads import router

app = FastAPI(title="DataForge")
app.include_router(router)
app.include_router(catalog_router)
app.middleware("http")(guard)
ResourceId = Annotated[int, Path(ge=1, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2**63 - 1)]
Filter = Annotated[str | None, Query(min_length=1, max_length=128, pattern=r"^[^\x00]+$")]


@contextmanager
def _cursor():
    try:
        with get_connection() as conn, conn.cursor(row_factory=dict_row) as cur:
            yield cur
    except (psycopg.OperationalError, psycopg.InterfaceError, KeyError) as exc:
        raise HTTPException(503, "Database unavailable") from exc
    except psycopg.Error as exc:
        raise HTTPException(500, "Database query failed") from exc


def _require_run(cur, run_id):
    cur.execute("SELECT 1 FROM ingestion_runs WHERE id = %s", (run_id,))
    if cur.fetchone() is None:
        raise HTTPException(404, "Run not found")


@app.get("/health", response_model=Health)
def health():
    with _cursor() as cur:
        cur.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/datasets", response_model=list[Dataset])
def datasets(limit: Limit = 50, offset: Offset = 0):
    with _cursor() as cur:
        cur.execute("SELECT id, name FROM datasets ORDER BY id LIMIT %s OFFSET %s",
                    (limit, offset))
        return cur.fetchall()


@app.get("/datasets/{dataset_id}/runs", response_model=list[Run])
def runs(dataset_id: ResourceId, limit: Limit = 50, offset: Offset = 0):
    with _cursor() as cur:
        cur.execute("SELECT 1 FROM datasets WHERE id = %s", (dataset_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, "Dataset not found")
        cur.execute(
            """SELECT id, dataset_id, created_at, image_count, failed_file_count, duplicate_count
               FROM ingestion_runs WHERE dataset_id = %s
               ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
            (dataset_id, limit, offset),
        )
        return cur.fetchall()


@app.get("/runs/{run_id}/report", response_model=Report)
def report(run_id: ResourceId):
    with _cursor() as cur:
        cur.execute(
            """SELECT id, dataset_id, created_at, image_count, failed_file_count,
                      duplicate_count, min_resolution, candidate_count, total_storage_bytes,
                      formats, quality_issue_counts, phash_threshold,
                      (SELECT count(*) FROM near_duplicates n
                       WHERE n.run_id=ingestion_runs.id) AS near_duplicate_count
               FROM ingestion_runs WHERE id = %s""",
            (run_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "Run not found")
        return row


@app.get("/runs/{run_id}/images", response_model=list[Image])
def images(run_id: ResourceId, limit: Limit = 50, offset: Offset = 0,
           image_format: Annotated[Filter, Query(alias="format")] = None,
           duplicate: bool | None = None, issue: Filter = None):
    with _cursor() as cur:
        _require_run(cur, run_id)
        cur.execute(
            """SELECT id, phash, filename, width, height, format, colour_mode, file_size_bytes,
                      pixel_count, sha256, duplicate, bucket, object_key,
                      ARRAY(SELECT q.issue FROM quality_issues q
                            WHERE q.run_id = i.run_id AND q.filename = i.filename
                            ORDER BY q.issue) AS issues
               FROM images i
               WHERE run_id = %(run)s
                 AND (%(fmt)s::text IS NULL OR upper(format) = upper(%(fmt)s))
                 AND (%(dup)s::boolean IS NULL OR duplicate = %(dup)s)
                 AND (%(issue)s::text IS NULL OR EXISTS (
                     SELECT 1 FROM quality_issues q WHERE q.run_id = i.run_id
                     AND q.filename = i.filename AND q.issue = %(issue)s))
               ORDER BY filename LIMIT %(limit)s OFFSET %(offset)s""",
            dict(run=run_id, fmt=image_format, dup=duplicate, issue=issue,
                 limit=limit, offset=offset),
        )
        return cur.fetchall()


@app.get("/runs/{run_id}/failures", response_model=list[Failure])
def failures(run_id: ResourceId, limit: Limit = 50, offset: Offset = 0):
    with _cursor() as cur:
        _require_run(cur, run_id)
        cur.execute(
            """SELECT filename, reason FROM ingestion_failures WHERE run_id = %s
               ORDER BY filename LIMIT %s OFFSET %s""",
            (run_id, limit, offset),
        )
        return cur.fetchall()


@app.get("/runs/{run_id}/status", response_model=RunStatus)
def run_status(run_id: ResourceId):
    with _cursor() as cur:
        cur.execute("""
            SELECT id, dataset_id, created_at, status, started_at, finished_at,
                   candidate_count, processed_count, image_count, failed_file_count,
                   duplicate_count, error_code FROM ingestion_runs WHERE id=%s
        """, (run_id,))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "Run not found")
        return row


@app.get("/runs/{run_id}/near-duplicates", response_model=list[NearDuplicate])
def near_duplicates(run_id: ResourceId, limit: Limit = 50, offset: Offset = 0):
    with _cursor() as cur:
        _require_run(cur, run_id)
        cur.execute("""
            SELECT n.image_id_a, n.image_id_b, a.filename AS filename_a,
                   b.filename AS filename_b, n.distance, n.method
            FROM near_duplicates n
            JOIN images a ON (a.run_id, a.id) = (n.run_id, n.image_id_a)
            JOIN images b ON (b.run_id, b.id) = (n.run_id, n.image_id_b)
            WHERE n.run_id = %s ORDER BY n.distance, n.image_id_a, n.image_id_b
            LIMIT %s OFFSET %s
        """, (run_id, limit, offset))
        return cur.fetchall()
