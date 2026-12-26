BEGIN;

CREATE TABLE IF NOT EXISTS datasets (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE CHECK (btrim(name) <> '')
);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_id bigint NOT NULL REFERENCES datasets(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    dataset_directory text NOT NULL,
    min_resolution bigint NOT NULL CHECK (min_resolution > 0),
    candidate_count bigint NOT NULL,
    image_count bigint NOT NULL,
    total_storage_bytes bigint NOT NULL,
    duplicate_count bigint NOT NULL,
    failed_file_count bigint NOT NULL,
    formats jsonb NOT NULL,
    quality_issue_counts jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS images (
    run_id bigint NOT NULL REFERENCES ingestion_runs(id),
    filename text NOT NULL,
    width integer NOT NULL,
    height integer NOT NULL,
    format text NOT NULL,
    colour_mode text NOT NULL,
    file_size_bytes bigint NOT NULL,
    pixel_count bigint NOT NULL,
    sha256 text NOT NULL,
    duplicate boolean NOT NULL,
    bucket text,
    object_key text,
    PRIMARY KEY (run_id, filename)
);

CREATE TABLE IF NOT EXISTS quality_issues (
    run_id bigint NOT NULL,
    filename text NOT NULL,
    issue text NOT NULL,
    PRIMARY KEY (run_id, filename, issue),
    FOREIGN KEY (run_id, filename) REFERENCES images(run_id, filename)
);

CREATE TABLE IF NOT EXISTS ingestion_failures (
    run_id bigint NOT NULL REFERENCES ingestion_runs(id),
    filename text NOT NULL,
    reason text NOT NULL,
    message text NOT NULL,
    PRIMARY KEY (run_id, filename)
);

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
ALTER TABLE images
    ADD COLUMN IF NOT EXISTS id bigint GENERATED ALWAYS AS IDENTITY,
    ADD COLUMN IF NOT EXISTS phash text CHECK (phash ~ '^[0-9a-f]{16}$');
CREATE UNIQUE INDEX IF NOT EXISTS images_run_id_id ON images(run_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS images_id ON images(id);

ALTER TABLE ingestion_runs ADD COLUMN IF NOT EXISTS phash_threshold smallint
    CHECK (phash_threshold BETWEEN 0 AND 64);

CREATE TABLE IF NOT EXISTS near_duplicates (
    run_id bigint NOT NULL,
    image_id_a bigint NOT NULL,
    image_id_b bigint NOT NULL,
    distance smallint NOT NULL CHECK (distance BETWEEN 0 AND 64),
    method text NOT NULL DEFAULT 'phash' CHECK (method = 'phash'),
    PRIMARY KEY (run_id, image_id_a, image_id_b),
    CHECK (image_id_a < image_id_b),
    FOREIGN KEY (run_id, image_id_a) REFERENCES images(run_id, id),
    FOREIGN KEY (run_id, image_id_b) REFERENCES images(run_id, id)
);

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS image_embeddings (
    image_id bigint NOT NULL REFERENCES images(id) ON DELETE CASCADE,
    model_name text NOT NULL CHECK (model_name ~ '[^[:space:]]'),
    model_version text NOT NULL CHECK (model_version ~ '[^[:space:]]'),
    embedding vector(512) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (image_id, model_name, model_version)
);

CREATE TABLE IF NOT EXISTS snapshots (
    run_id bigint PRIMARY KEY REFERENCES ingestion_runs(id),
    published_at timestamptz NOT NULL DEFAULT now(),
    manifest jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS access_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at_time timestamptz DEFAULT now(),
    actor text,
    method text,
    route text,
    status integer
);
COMMIT;
