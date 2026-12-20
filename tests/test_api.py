"""HTTP contracts and integration with persisted ingestion reports."""

import psycopg
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.api import app
from src.persistence import save_report
from src.reporting import analyze_dataset


@pytest.fixture
def client():
    with TestClient(app) as http:
        yield http


@pytest.fixture
def run(db, tmp_path):
    Image.new("RGB", (10, 10)).save(tmp_path / "a.png")
    (tmp_path / "b.png").write_bytes((tmp_path / "a.png").read_bytes())
    Image.new("RGB", (100, 100)).save(tmp_path / "c.jpg")
    for name in ("e.png", "d.png"):
        (tmp_path / name).write_bytes(b"broken")
    return save_report(analyze_dataset(tmp_path), "photos")


def test_browse_reports(client, run, tmp_path):
    assert client.get("/health").json() == {"status": "ok"}
    second = save_report(analyze_dataset(tmp_path), "photos")
    save_report(analyze_dataset(tmp_path), "another")
    datasets = client.get("/datasets?limit=1").json()
    assert len(datasets) == 1 and datasets[0]["name"] == "photos"
    assert client.get("/datasets?offset=1").json()[0]["name"] == "another"
    path = f"/datasets/{datasets[0]['id']}/runs"
    assert [r["id"] for r in client.get(path).json()] == [second, run]
    assert client.get(path + "?offset=1&limit=1").json()[0]["id"] == run
    report = client.get(f"/runs/{run}/report").json()
    assert report["formats"] == {"PNG": 2, "JPEG": 1}
    assert report["quality_issue_counts"] == {"low_resolution": 2}
    assert report["candidate_count"] == 5 and report["duplicate_count"] == 1
    assert report["failed_file_count"] == 2 and "dataset_directory" not in report
    assert client.get(f"/runs/{run}/failures?offset=1&limit=1").json() == [
        {"filename": "e.png", "reason": "corrupt_or_unsupported"}
    ]


def test_image_filters(client, run, db):
    path = f"/runs/{run}/images"
    db.execute("INSERT INTO quality_issues VALUES (%s, %s, %s)", (run, "b.png", "extra"))
    rows = client.get(path + "?format=png&duplicate=true&issue=low_resolution").json()
    assert len(rows) == 1 and rows[0]["filename"] == "b.png"
    assert rows[0]["issues"] == ["extra", "low_resolution"]
    assert client.get(path + "?duplicate=false&offset=1&limit=1").json()[0]["filename"] == "c.jpg"
    assert client.get(path + "?issue=extra&format=JPEG").json() == []
    assert client.get(path, params={"issue": "' OR TRUE --"}).json() == []
    assert client.get(path + "?offset=100").json() == []


def test_empty_and_missing(client, db, tmp_path):
    assert client.get("/datasets").json() == []
    for path in ("/datasets/1/runs", "/runs/1/images", "/runs/1/report", "/runs/1/failures"):
        assert client.get(path).status_code == 404
    run = save_report(analyze_dataset(tmp_path), "empty")
    for suffix in ("images", "failures"):
        assert client.get(f"/runs/{run}/{suffix}").json() == []


def test_invalid_parameters(client):
    for query in ("limit=0", "limit=101", "offset=-1", "duplicate=maybe", "issue="):
        assert client.get("/runs/1/images?" + query).status_code == 422


@pytest.mark.parametrize("path", [
    "/datasets/0/runs",
    "/runs/-1/report",
    "/runs/9223372036854775808/status",
    "/runs/not-an-id/near-duplicates",
])
def test_invalid_resource_id_is_rejected_before_database_access(client, path, monkeypatch):
    monkeypatch.setattr("src.api.get_connection", lambda: pytest.fail("Unexpected database access"))
    response = client.get(path)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][0] == "path"


def test_unavailable(client, monkeypatch):
    def unavailable():
        raise psycopg.OperationalError("private connection details")

    monkeypatch.setattr("src.api.get_connection", unavailable)
    for path in ("/health", "/datasets", "/runs/1/report"):
        response = client.get(path)
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable"}
