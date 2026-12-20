BEGIN;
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
COMMIT;
