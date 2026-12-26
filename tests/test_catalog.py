import io
import time
import numpy as np
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from pgvector.psycopg import register_vector
from src.api import app
from src import catalog
from src.embeddings import get_embedding, save_embedding


def picture(colour):
    b = io.BytesIO()
    Image.new("RGB", (40, 40), colour).save(b, "PNG")
    return b.getvalue()


def test_visual(monkeypatch):
    monkeypatch.delenv("CLIP_REVISION", raising=False)
    red, blue = [catalog.describe(picture(x)) for x in ("red", "blue")]
    assert red @ red == 1 and red @ blue == 0
    for bad in ([1], np.zeros(512), [np.nan] * 512):
        with pytest.raises(ValueError):
            catalog.unit(bad)


def test_catalog(db, monkeypatch):
    monkeypatch.delenv("CLIP_REVISION", raising=False)
    register_vector(db)
    db.execute("INSERT INTO datasets(name) VALUES ('demo')")
    db.execute("""INSERT INTO ingestion_runs(dataset_id,dataset_directory,min_resolution,candidate_count,
        image_count,total_storage_bytes,duplicate_count,failed_file_count,formats,quality_issue_counts)
        SELECT 1,'demo',1,3,3,300,0,0,'{}','{}' FROM generate_series(1,2)""")
    for run, name, color in [
        (1, "a", "red"),
        (1, "b", "blue"),
        (1, "c", "red"),
        (2, "d", "red"),
    ]:
        i = db.execute(
            """INSERT INTO images(run_id,filename,width,height,format,colour_mode,
        file_size_bytes,pixel_count,sha256,duplicate) VALUES (%s,%s,40,40,'PNG','RGB',100,1600,'x',false)
        RETURNING id""",
            (run, name),
        ).fetchone()[0]
        for _ in range(2):
            catalog.save(db, i, catalog.describe(picture(color)))
    assert db.execute("SELECT count(*) FROM image_embeddings").fetchone() == (4,)
    assert get_embedding(1, *catalog.encoder()) == catalog.describe(picture("red")).tolist()
    assert catalog.nearest(db, 2, 1, 5) is None
    save_embedding(2, "rgb-histogram", "other", catalog.describe(picture("red")))
    assert len(catalog.nearest(db, 1, 1, 5)) == 2
    save_embedding(2, *catalog.encoder(), [0.0] * 512)
    assert catalog.nearest(db, 1, 2, 5) is None
    assert [m["image_id"] for m in catalog.nearest(db, 1, 1, 5)] == [3]
    save_embedding(2, *catalog.encoder(), catalog.describe(picture("blue")))
    monkeypatch.setenv("DF_READER_KEY", "r" * 32)
    monkeypatch.setenv("DF_EDITOR_KEY", "e" * 32)
    client = TestClient(app)
    assert client.get("/health").status_code == 401
    client.headers["X-API-Key"] = "r" * 32
    assert client.post("/runs/1/publish").status_code == 403
    assert [
        m["filename"] for m in client.get("/runs/1/similar/1").json()["matches"]
    ] == ["c", "b"]
    client.headers["X-API-Key"] = "e" * 32
    assert client.post("/runs/1/publish").json() == client.get("/versions/1").json()
    assert db.execute("SELECT count(*) FROM access_log").fetchone() == (5,)
    samples = []
    for _ in range(100):
        start = time.perf_counter()
        catalog.nearest(db, 1, 1, 2)
        samples.append((time.perf_counter() - start) * 1000)
    print("3-image SQL lookup p95 ms", sorted(samples)[94])


def test_index_uploaded_run(db, monkeypatch):
    from src.tasks import build_index

    monkeypatch.delenv("CLIP_REVISION", raising=False)
    client = TestClient(app)
    r = client.post(
        "/datasets/upload",
        data={"dataset_name": "palette"},
        files=[
            ("files", (f"{i}.png", picture(color), "image/png"))
            for i, color in enumerate(["red", "blue", "red"])
        ],
    )
    assert r.status_code == 201, r.text
    run = r.json()["run_id"]
    monkeypatch.setattr(
        build_index, "delay", lambda rid: build_index.apply(args=[rid], throw=True)
    )
    assert client.post(f"/runs/{run}/index").status_code == 202
    assert catalog.index_run(run) == 0
    first = db.execute("SELECT id FROM images WHERE filename='0.png'").fetchone()[0]
    assert (
        client.get(f"/runs/{run}/similar/{first}?k=1").json()["matches"][0]["filename"]
        == "2.png"
    )
