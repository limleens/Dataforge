BEGIN;

-- The imported release also used number 004. Support either upgrade order.
DO $migration$
BEGIN
    IF to_regclass('embeddings') IS NULL THEN
        IF to_regclass('image_embeddings') IS NULL THEN
            RAISE EXCEPTION 'Apply migration 004_image_embeddings.sql first';
        END IF;
        RETURN;
    END IF;

    IF to_regclass('image_embeddings') IS NULL THEN
        -- Imported catalog only. Renaming preserves keys, timestamps and the FK.
        ALTER TABLE embeddings RENAME TO image_embeddings;
        ALTER TABLE image_embeddings RENAME COLUMN model TO model_name;
        ALTER TABLE image_embeddings RENAME COLUMN revision TO model_version;
        ALTER TABLE image_embeddings RENAME COLUMN features TO embedding;
        ALTER TABLE image_embeddings
            ADD CHECK (model_name ~ '[^[:space:]]'),
            ADD CHECK (model_version ~ '[^[:space:]]');
    ELSE
        -- Both releases were applied. Never overwrite an existing vector.
        LOCK TABLE embeddings, image_embeddings IN ACCESS EXCLUSIVE MODE;
        IF EXISTS (
            SELECT 1 FROM embeddings old
            JOIN image_embeddings current_row
              ON (current_row.image_id, current_row.model_name, current_row.model_version)
               = (old.image_id, old.model, old.revision)
            WHERE current_row.embedding IS DISTINCT FROM old.features
        ) THEN
            RAISE EXCEPTION 'Conflicting embeddings for the same image, model and version. Resolve before migrating.';
        END IF;

        INSERT INTO image_embeddings (image_id, model_name, model_version, embedding, created_at)
        SELECT image_id, model, revision, features, created_at FROM embeddings
        ON CONFLICT (image_id, model_name, model_version) DO NOTHING;
        ALTER TABLE embeddings RENAME TO embeddings_legacy;
    END IF;
END
$migration$;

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
