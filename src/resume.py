"""Resubmit an interrupted or failed async run without resetting its checkpoints."""

import argparse

from src.database import get_connection
from src.jobs import mark_failed
from src.tasks import ingest


def resume(run_id):
    with get_connection() as conn:
        row = conn.execute("""
            UPDATE ingestion_runs SET status='queued', finished_at=NULL, error_code=NULL
            WHERE id=%s AND status='failed'
              AND EXISTS (SELECT 1 FROM ingestion_inputs WHERE run_id=ingestion_runs.id)
            RETURNING id
        """, (run_id,)).fetchone()
        if not row:
            row = conn.execute("""
                SELECT id FROM ingestion_runs WHERE id=%s AND status IN ('queued','processing')
            """, (run_id,)).fetchone()
        if not row:
            raise ValueError("No resumable run")
    try:
        ingest.delay(run_id)
    except Exception:
        mark_failed(run_id, "broker")
        raise RuntimeError("Could not publish recovery task") from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=int)
    try:
        resume(parser.parse_args().run_id)
    except (ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")
