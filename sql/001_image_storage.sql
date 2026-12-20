BEGIN;
ALTER TABLE images
    ADD COLUMN IF NOT EXISTS bucket text,
    ADD COLUMN IF NOT EXISTS object_key text;
COMMIT;
