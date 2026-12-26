BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS image_embeddings (
    image_id bigint NOT NULL REFERENCES images(id) ON DELETE CASCADE,
    model_name text NOT NULL CHECK (model_name ~ '[^[:space:]]'),
    model_version text NOT NULL CHECK (model_version ~ '[^[:space:]]'),
    embedding vector(512) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (image_id, model_name, model_version)
);
COMMIT;
