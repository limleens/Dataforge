BEGIN;
ALTER TABLE ingestion_runs
    ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'completed'
        CHECK (status IN ('queued','processing','completed','completed_with_errors','failed')),
    ADD COLUMN IF NOT EXISTS started_at timestamptz,
    ADD COLUMN IF NOT EXISTS finished_at timestamptz,
    ADD COLUMN IF NOT EXISTS error_code text,
    ADD COLUMN IF NOT EXISTS processed_count bigint
        GENERATED ALWAYS AS (image_count + failed_file_count) STORED;

UPDATE ingestion_runs SET started_at = created_at, finished_at = created_at,
    status = CASE WHEN failed_file_count > 0 THEN 'completed_with_errors' ELSE 'completed' END
WHERE status = 'completed' AND finished_at IS NULL;

CREATE TABLE IF NOT EXISTS ingestion_inputs (
    run_id bigint NOT NULL REFERENCES ingestion_runs(id),
    position integer NOT NULL CHECK (position >= 0),
    filename text NOT NULL,
    bucket text NOT NULL,
    object_key text NOT NULL,
    PRIMARY KEY (run_id, position),
    UNIQUE (run_id, filename),
    UNIQUE (bucket, object_key)
);
COMMIT;
