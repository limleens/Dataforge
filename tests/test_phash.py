"""Pattern-based tests for pHash, persistence and worker checkpoints."""

import re
from pathlib import Path
from unittest.mock import Mock

import psycopg
import pytest
from fastapi.testclient import TestClient

from evaluate_phash import encoded, pattern
from src import jobs
from src.api import app
from src.perceptual import WINDOW, hamming, matches, threshold
from src.persistence import save_report
from src.reporting import analyze_dataset


@pytest.fixture
def samples(tmp_path, monkeypatch):
    monkeypatch.setenv("PHASH_MAX_DISTANCE", "5")
    base = pattern(7)
    files = {
        "a.png": encoded(base, "PNG"),
        "b.png": encoded(base, "PNG"),
        "c.png": encoded(base.resize((96, 72)), "PNG"),
        "d.jpg": encoded(base, "JPEG", quality=25),
        "e.bmp": encoded(base, "BMP"),
        "f.png": encoded(pattern(507), "PNG"),
        "g.png": b"broken",
    }
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    return files


def test_patterns(samples, tmp_path):
    report = analyze_dataset(tmp_path)
    assert report.failed_files[0].filename == "g.png"
    a, b, c, d, e, f = report.images
    assert a.sha256 == b.sha256 and b.duplicate
    assert all(re.fullmatch("[0-9a-f]{16}", img.phash) for img in report.images)
    assert a.phash == b.phash == e.phash
    assert all(not img.duplicate and hamming(a.phash, img.phash) <= 5 for img in (c, d, e))
    assert hamming(a.phash, f.phash) > 10
    assert report.duplicate_count == 1 and report.near_duplicate_count == 6


def test_boundary_and_window(monkeypatch):
    assert hamming("0" * 16, "f" * 16) == 64
    rows = [(1, "0" * 16), (2, "000000000000001f")]
    assert list(matches(rows, 5)) == [(1, 2, 5)]
    assert not list(matches(rows, 4))
    prior = [(i, "0" * 16) for i in range(WINDOW + 1)]
    found = list(matches([(WINDOW + 1, "0" * 16)], 0, previous=prior))
    assert len(found) == WINDOW and found[0][0] == 1
    monkeypatch.setenv("PHASH_MAX_DISTANCE", "65")
    with pytest.raises(ValueError):
        threshold()


def test_api_and_constraints(db, samples, tmp_path):
    report = analyze_dataset(tmp_path)
    rid = save_report(report, "patterns")
    other = save_report(report, "patterns")
    with TestClient(app) as client:
        path = f"/runs/{rid}/near-duplicates"
        pairs = client.get(path).json()
        assert len(pairs) == client.get(f"/runs/{rid}/report").json()["near_duplicate_count"] == 6
        assert client.get(path + "?limit=2&offset=1").json() == pairs[1:3]
        assert client.get(path + "?limit=101").status_code == 422
        assert client.get("/runs/999/near-duplicates").status_code == 404
        imgs = {i["id"]: i for i in client.get(f"/runs/{rid}/images").json()}
        for pair in pairs:
            a, b = imgs[pair["image_id_a"]], imgs[pair["image_id_b"]]
            assert not a["duplicate"] and not b["duplicate"]
            assert pair["method"] == "phash"
            assert (pair["filename_a"], pair["filename_b"]) == (a["filename"], b["filename"])
            assert pair["distance"] == hamming(a["phash"], b["phash"]) <= 5
    a, b = pairs[0]["image_id_a"], pairs[0]["image_id_b"]
    for args in ((rid, a, b), (rid, b, a), (other, a, b)):
        with pytest.raises(psycopg.IntegrityError):
            db.execute("INSERT INTO near_duplicates VALUES (%s,%s,%s,0,'phash')", args)


def test_worker_resume_and_threshold(db, samples, monkeypatch):
    store = Mock(bucket="test")
    store.retrieve.side_effect = samples.__getitem__
    monkeypatch.setattr(jobs, "Storage", lambda: store)
    rid = jobs.queue_run("patterns", {name: ("test", name) for name in samples})
    monkeypatch.setenv("PHASH_MAX_DISTANCE", "0")
    jobs.process_run(rid)
    jobs.process_run(rid)
    assert store.retrieve.call_count == 7
    assert db.execute("SELECT count(*) FROM near_duplicates").fetchone() == (6,)
    assert db.execute("SELECT duplicate_count, failed_file_count, phash_threshold FROM ingestion_runs").fetchone() == (1, 1, 5)


def test_repeat_migration(db, samples, tmp_path):
    save_report(analyze_dataset(tmp_path), "legacy")
    db.execute("CREATE SCHEMA legacy")
    db.execute("CREATE TABLE legacy.images AS SELECT run_id, filename FROM images")
    db.execute("CREATE TABLE legacy.ingestion_runs AS SELECT id FROM ingestion_runs")
    db.execute("ALTER TABLE legacy.ingestion_runs ADD PRIMARY KEY (id)")
    db.execute("SET search_path TO legacy, public")
    directory = Path(__file__).resolve().parents[1] / "sql"
    for name in ("003_phash.sql", "004_image_embeddings.sql", "005_catalog.sql"):
        for _ in range(2):
            db.execute((directory / name).read_text())
    assert db.execute("SELECT count(DISTINCT id), count(phash) FROM images").fetchone() == (6, 0)
    for table in ("image_embeddings", "snapshots", "access_log"):
        assert db.execute("SELECT to_regclass(%s)", ("legacy." + table,)).fetchone()[0]
