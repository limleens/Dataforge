"""Store a complete dataset report in PostgreSQL."""

from psycopg.types.json import Jsonb

from src.database import get_connection
from src.perceptual import WINDOW, matches
from src.reporting import DatasetReport


def save_report(report: DatasetReport, dataset_name: str, *,
                objects: dict[str, tuple[str, str]] | None = None) -> int:
    """Commit one report atomically and return its new ingestion run ID."""
    if not dataset_name.strip():
        raise ValueError("Dataset name cannot be blank.")

    # The connection context commits on success and rolls back on exceptions.
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO datasets (name) VALUES (%s) ON CONFLICT (name) DO NOTHING",
            (dataset_name,),
        )
        cur.execute(
            """
            INSERT INTO ingestion_runs (
                dataset_id, dataset_directory, min_resolution, candidate_count,
                image_count, total_storage_bytes, duplicate_count, failed_file_count,
                formats, quality_issue_counts, status, started_at, finished_at, phash_threshold
            ) VALUES (
                (SELECT id FROM datasets WHERE name = %s),
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now(), %s
            ) RETURNING id
            """,
            (dataset_name, report.dataset_directory, report.min_resolution,
             report.candidate_count, report.image_count, report.total_storage_bytes,
             report.duplicate_count, report.failed_file_count, Jsonb(report.formats),
             Jsonb(report.quality_issue_counts),
             "completed_with_errors" if report.failed_file_count else "completed",
             report.phash_threshold),
        )
        run_id, = cur.fetchone()
        insert_results(cur, run_id, report, objects)
    return run_id


def insert_results(cur, run_id, report, objects, *, incremental=False):
    """Insert file results within the caller's transaction."""
    cur.executemany(
        """
        INSERT INTO images (
            run_id, filename, width, height, format, colour_mode,
            file_size_bytes, pixel_count, sha256, duplicate, phash, bucket, object_key
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        ((run_id, img.filename, img.width, img.height, img.format, img.colour_mode,
          img.file_size_bytes, img.pixel_count, img.sha256, img.duplicate, img.phash,
          *(objects[img.filename] if objects is not None else (None, None)))
         for img in report.images),
    )
    cur.executemany(
        "INSERT INTO quality_issues (run_id, filename, issue) VALUES (%s, %s, %s)",
        ((run_id, img.filename, issue) for img in report.images for issue in img.issues),
    )
    cur.executemany(
        """
        INSERT INTO ingestion_failures (run_id, filename, reason, message)
        VALUES (%s, %s, %s, %s)
        """,
        ((run_id, f.filename, f.reason, f.message) for f in report.failed_files),
    )
    if report.phash_threshold is None or not any(not img.duplicate for img in report.images):
        return
    cur.execute("""
        SELECT id, phash FROM images
        WHERE run_id=%s AND NOT duplicate AND phash IS NOT NULL
        ORDER BY id DESC LIMIT %s
    """, (run_id, WINDOW + 1 if incremental else None))
    records = cur.fetchall()[::-1]
    # A worker checkpoint inserts one representative. Earlier pairs already exist.
    split = len(records) - 1 if incremental else 0
    pairs = matches(records[split:], report.phash_threshold, previous=records[:split])
    cur.executemany("""
        INSERT INTO near_duplicates(run_id, image_id_a, image_id_b, distance)
        VALUES (%s, %s, %s, %s)
    """, ((run_id, a, b, distance) for a, b, distance in pairs))
