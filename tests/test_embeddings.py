"""Synthetic inputs only. Integration tests use the disposable Compose fixture."""

from pathlib import Path

import psycopg
import pytest
from PIL import Image

from src.embeddings import embedding_exists, get_embedding, save_embedding
from src.persistence import save_report
from src.reporting import analyze_dataset

VECTOR = [i / 512 for i in range(512)]


@pytest.fixture
def image_id(db, tmp_path):
    Image.new("RGB", (80, 80)).save(tmp_path / "synthetic.png")
    run_id = save_report(analyze_dataset(tmp_path), "synthetic")
    return db.execute("SELECT id FROM images WHERE run_id=%s", (run_id,)).fetchone()[0]


@pytest.mark.parametrize("size", [0, 511, 513])
def test_invalid_dimensions(size):
    with pytest.raises(ValueError, match="512"):
        save_embedding(1, "model", "v1", [0.0] * size)


@pytest.mark.parametrize("bad", [None, "1", True, 1j, float("nan"), float("inf"),
                                 -float("inf"), 1e100, 10**500])
def test_invalid_component(bad):
    with pytest.raises(ValueError):
        save_embedding(1, "model", "v1", [bad] + VECTOR[1:])


def test_round_trip_and_update(db, image_id):
    key = (image_id, "test's model", "v1")
    assert not embedding_exists(*key)
    assert get_embedding(*key) is None
    save_embedding(*key, VECTOR)
    assert embedding_exists(*key)
    assert get_embedding(*key) == VECTOR
    query = "SELECT created_at, xmin, vector_dims(embedding) FROM image_embeddings"
    original = db.execute(query).fetchone()
    assert original[0] and original[2] == 512
    save_embedding(*key, VECTOR)
    assert db.execute(query).fetchall() == [original]
    save_embedding(*key, reversed(VECTOR))
    assert get_embedding(*key) == VECTOR[::-1]
    assert db.execute("SELECT created_at FROM image_embeddings").fetchall() == [(original[0],)]


def test_model_versions_and_cascade(db, image_id):
    for name, version, value in [("a", "1", 1), ("a", "2", 2), ("b", "1", 3)]:
        save_embedding(image_id, name, version, [value] * 512)
    assert get_embedding(image_id, "a", "1") == [1] * 512
    assert get_embedding(image_id, "a", "2") == [2] * 512
    assert get_embedding(image_id, "b", "1") == [3] * 512
    db.execute("DELETE FROM images WHERE id=%s", (image_id,))
    assert db.execute("SELECT count(*) FROM image_embeddings").fetchone() == (0,)


def test_missing_image(db):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        save_embedding(999, "test", "1", VECTOR)


def test_database_constraints(db, image_id):
    for name, version in [(" ", "1"), ("model", "\t")]:
        with pytest.raises(psycopg.errors.CheckViolation):
            save_embedding(image_id, name, version, VECTOR)
    with pytest.raises(psycopg.errors.DataException):
        db.execute("""INSERT INTO image_embeddings(image_id, model_name, model_version, embedding)
                      VALUES (%s, 'test', '1', '[1,2]')""", (image_id,))


def test_upgrade_from_existing_images(db, image_id):
    migration = Path(__file__).resolve().parents[1] / "sql/004_image_embeddings.sql"
    db.execute("CREATE SCHEMA phase8")
    db.execute("CREATE TABLE phase8.images (id bigint PRIMARY KEY)")
    db.execute("INSERT INTO phase8.images SELECT id FROM public.images")
    db.execute("SET search_path TO phase8, public")
    db.execute(migration.read_text())
    db.execute("""INSERT INTO phase8.image_embeddings(image_id, model_name, model_version, embedding)
                  VALUES (%s, 'test', '1', %s::vector)""", (image_id, str(VECTOR)))
    db.execute(migration.read_text())
    assert db.execute("SELECT id FROM phase8.images").fetchall() == [(image_id,)]
    assert db.execute("SELECT image_id FROM phase8.image_embeddings").fetchall() == [(image_id,)]


SQL = Path(__file__).resolve().parents[1] / "sql"


def legacy_catalog(db, image_id):
    # Reproduce the imported table independently of the current schema.
    db.execute("""
        CREATE TABLE embeddings (
            image_id bigint REFERENCES images(id) ON DELETE CASCADE,
            model text NOT NULL, revision text NOT NULL, features vector(512) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (image_id, model, revision)
        )
    """)
    db.execute("""INSERT INTO embeddings(image_id, model, revision, features, created_at)
                  VALUES (%s, 'legacy', '1', %s::vector, '2025-01-01 UTC')""",
               (image_id, str(VECTOR)))


@pytest.mark.parametrize("both", [False, True])
def test_catalog_upgrade(db, image_id, both):
    if both:
        save_embedding(image_id, "legacy", "1", VECTOR)
        save_embedding(image_id, "other", "2", VECTOR)
    else:
        db.execute("ALTER TABLE image_embeddings RENAME TO unused_fixture_table")
    legacy_catalog(db, image_id)
    db.execute("""INSERT INTO embeddings(image_id, model, revision, features, created_at)
                  VALUES (%s, 'legacy', '2', %s::vector, '2025-01-01 UTC')""",
               (image_id, str(VECTOR[::-1])))
    for _ in range(2):
        db.execute((SQL / "005_catalog.sql").read_text())
    assert db.execute("SELECT to_regclass('embeddings')").fetchone() == (None,)
    assert get_embedding(image_id, "legacy", "1") == VECTOR
    assert get_embedding(image_id, "legacy", "2") == VECTOR[::-1]
    assert db.execute("""SELECT created_at = '2025-01-01 UTC' FROM image_embeddings
                         WHERE model_name='legacy' AND model_version='2'""").fetchone() == (True,)
    if both:
        assert get_embedding(image_id, "other", "2") == VECTOR
        assert db.execute("SELECT count(*) FROM embeddings_legacy").fetchone() == (2,)


def test_catalog_conflict_rolls_back(db, image_id):
    legacy_catalog(db, image_id)
    save_embedding(image_id, "legacy", "1", VECTOR[::-1])
    with pytest.raises(psycopg.errors.RaiseException, match="Conflicting embeddings"):
        db.execute((SQL / "005_catalog.sql").read_text())
    db.execute("ROLLBACK")
    assert get_embedding(image_id, "legacy", "1") == VECTOR[::-1]
    assert db.execute("SELECT features = %s::vector FROM embeddings", (str(VECTOR),)).fetchone() == (True,)
