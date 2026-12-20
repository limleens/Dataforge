"""Durable upload manifests and per-file PostgreSQL checkpoints."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from botocore.exceptions import ClientError
from psycopg.types.json import Jsonb

from src.database import get_connection
from src.ingestion import PixelLimitExceeded
from src.perceptual import threshold
from src.persistence import insert_results
from src.reporting import FileFailure, analyze_dataset
from src.storage import Storage, StorageError
from src.limits import MAX_BYTES, MAX_PIXELS


def queue_run(name, objects):
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO datasets(name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        cur.execute("""
            INSERT INTO ingestion_runs(dataset_id, dataset_directory, min_resolution,
                candidate_count, image_count, total_storage_bytes, duplicate_count,
                failed_file_count, formats, quality_issue_counts, status, phash_threshold)
            SELECT id, 'upload', 64, %s, 0, 0, 0, 0, '{}', '{}', 'queued', %s
            FROM datasets WHERE name = %s RETURNING id
        """, (len(objects), threshold(), name))
        run_id, = cur.fetchone()
        cur.executemany("""
            INSERT INTO ingestion_inputs(run_id, position, filename, bucket, object_key)
            VALUES (%s, %s, %s, %s, %s)
        """, ((run_id, i, name, bucket, key)
              for i, (name, (bucket, key)) in enumerate(objects.items())))
    return run_id


def mark_failed(run_id, code):
    with get_connection() as conn:
        conn.execute("""
            UPDATE ingestion_runs SET status='failed', finished_at=now(), error_code=%s
            WHERE id=%s AND (status='queued' OR (status='processing' AND %s <> 'broker'))
        """, (code, run_id, code))


def _analyze(data, name, minimum):
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        if len(data) > MAX_BYTES:
            raise StorageError("Unexpected object size")
        (directory / "input.png").write_bytes(data)
        try:
            report = analyze_dataset(directory, minimum, max_pixels=MAX_PIXELS)
        except PixelLimitExceeded:
            return None, FileFailure(name, "pixel_limit", "Image exceeds pixel limit")
        if report.failed_files:
            return None, FileFailure(name, report.failed_files[0].reason, "Invalid image")
        return report, None


def _checkpoint(conn, run_id, item, result):
    position, name, bucket, key = item
    report, failure = result
    with conn.transaction(), conn.cursor() as cur:
        # A second delivery may have advanced this run during download.
        cur.execute("""SELECT formats, quality_issue_counts, phash_threshold FROM ingestion_runs
                       WHERE id=%s AND processed_count=%s AND status='processing'
                       FOR UPDATE""", (run_id, position))
        counts = cur.fetchone()
        if counts is None:
            return
        formats, issues, maximum = counts
        size = duplicate = 0
        if failure:
            cur.execute("""INSERT INTO ingestion_failures(run_id, filename, reason, message)
                           VALUES (%s,%s,%s,%s)""",
                        (run_id, name, failure.reason, failure.message))
        else:
            img = report.images[0]
            cur.execute("SELECT 1 FROM images WHERE run_id=%s AND sha256=%s",
                        (run_id, img.sha256))
            img = replace(img, filename=name, duplicate=cur.fetchone() is not None)
            insert_results(cur, run_id, replace(report, images=[img], phash_threshold=maximum),
                           {name: (bucket, key)}, incremental=True)
            formats[img.format] = formats.get(img.format, 0) + 1
            for issue in img.issues:
                issues[issue] = issues.get(issue, 0) + 1
            size, duplicate = img.file_size_bytes, int(img.duplicate)
        cur.execute("""
            UPDATE ingestion_runs SET image_count=image_count+%s,
                failed_file_count=failed_file_count+%s, duplicate_count=duplicate_count+%s,
                total_storage_bytes=total_storage_bytes+%s, formats=%s, quality_issue_counts=%s,
                status=CASE WHEN processed_count+1 < candidate_count THEN 'processing'
                            WHEN failed_file_count+%s > 0 THEN 'completed_with_errors'
                            ELSE 'completed' END,
                finished_at=CASE WHEN processed_count+1=candidate_count THEN now() END
            WHERE id=%s
        """, (int(not failure), int(bool(failure)), duplicate, size, Jsonb(formats),
              Jsonb(issues), int(bool(failure)), run_id))


def process_run(run_id):
    with get_connection() as conn:
        conn.autocommit = True
        # Session lock disappears on worker death. No open transaction during I/O.
        if not conn.execute("SELECT pg_try_advisory_lock(%s)", (run_id,)).fetchone()[0]:
            return
        row = conn.execute("""
            UPDATE ingestion_runs SET status='processing', started_at=coalesce(started_at,now())
            WHERE id=%s AND status IN ('queued','processing')
            RETURNING processed_count, min_resolution
        """, (run_id,)).fetchone()
        if not row:
            return
        offset, minimum = row
        inputs = conn.execute("""
            SELECT position, filename, bucket, object_key FROM ingestion_inputs
            WHERE run_id=%s AND position >= %s ORDER BY position
        """, (run_id, offset)).fetchall()
        store = Storage()
        for item in inputs:
            _, name, bucket, key = item
            if bucket != store.bucket:
                raise StorageError("Unexpected bucket")
            try:
                data = store.retrieve(key)
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "NoSuchKey":
                    raise
                result = None, FileFailure(name, "missing_object", "Input object missing")
            else:
                result = _analyze(data, name, minimum)
            _checkpoint(conn, run_id, item, result)
