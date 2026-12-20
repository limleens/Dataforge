"""Phase 7 tests never publish to the shared development queue."""

from io import BytesIO
from unittest.mock import Mock

import psycopg
import pytest
from botocore.exceptions import EndpointConnectionError
from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError
from PIL import Image

from src import jobs, tasks, uploads
from src.api import app


@pytest.fixture
def batch(db, monkeypatch):
    buf = BytesIO()
    Image.new("RGB", (10, 10)).save(buf, "PNG")
    objects = {}
    store = Mock(bucket="private")

    def put(path):
        key = str(len(objects))
        objects[key] = path.read_bytes()
        return key

    store.upload.side_effect = put
    store.retrieve.side_effect = objects.__getitem__
    for module in (uploads, jobs):
        monkeypatch.setattr(module, "Storage", lambda: store)
    publish = Mock()
    monkeypatch.setattr(tasks.ingest, "delay", publish)
    with TestClient(app) as client:
        def submit():
            return client.post("/datasets/upload/async", data={"dataset_name": "test"},
                               files=[("files", ("a.png", buf.getvalue())),
                                      ("files", ("bad.png", b"invalid")),
                                      ("files", ("copy.png", buf.getvalue()))])
        yield client, submit, store, publish


def test_mixed_run_and_redelivery(batch, db):
    client, submit, store, publish = batch

    def committed(run_id):
        assert db.execute("SELECT count(*) FROM ingestion_inputs WHERE run_id=%s",
                          (run_id,)).fetchone() == (3,)

    publish.side_effect = committed
    response = submit()
    assert response.status_code == 202
    rid = response.json()["run_id"]
    publish.assert_called_once_with(rid)
    path = f"/runs/{rid}"
    assert client.get(path + "/status").json()["status"] == "queued"
    for _ in range(2):
        tasks.ingest.apply(args=[rid], throw=True)
    assert store.retrieve.call_count == 3
    status = client.get(path + "/status").json()
    assert status["status"] == "completed_with_errors"
    assert status["processed_count"] == 3 and status["duplicate_count"] == 1
    assert status["started_at"] and status["finished_at"]
    assert client.get(path + "/failures").json()[0]["filename"] == "bad.png"
    assert client.get(path + "/report").json()["quality_issue_counts"] == {"low_resolution": 2}
    assert client.get("/runs/999/status").status_code == 404


def test_broker_unavailable(batch):
    client, submit, _, publish = batch
    publish.side_effect = OperationalError("private details")
    result = submit()
    assert result.status_code == 503 and "private" not in result.text
    rid = result.json()["detail"]["run_id"]
    status = client.get(f"/runs/{rid}/status").json()
    assert (status["status"], status["error_code"]) == ("failed", "broker")


def test_resume_after_interruption(batch, db):
    _, submit, store, _ = batch
    rid = submit().json()["run_id"]
    read = store.retrieve.side_effect
    store.retrieve.side_effect = [read("0"), KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        jobs.process_run(rid)
    assert db.execute("SELECT processed_count FROM ingestion_runs").fetchone() == (1,)
    store.retrieve.side_effect = lambda key: read("0")
    jobs.process_run(rid)
    assert db.execute("SELECT status, duplicate_count FROM ingestion_runs").fetchone() == (
        "completed", 2)
    assert store.retrieve.call_count == 4


def test_minio_backoff_exhaustion(batch, db):
    _, submit, store, _ = batch
    rid = submit().json()["run_id"]
    store.retrieve.side_effect = EndpointConnectionError(endpoint_url="private")
    result = tasks.ingest.apply(args=[rid], throw=False)
    assert result.failed() and store.retrieve.call_count == 4
    assert db.execute("SELECT status, error_code FROM ingestion_runs").fetchone() == (
        "failed", "infrastructure")


def test_checkpoint_rollback(batch, db):
    _, submit, _, _ = batch
    rid = submit().json()["run_id"]
    db.execute("ALTER TABLE quality_issues ADD CHECK (issue <> 'low_resolution')")
    with pytest.raises(psycopg.errors.CheckViolation):
        jobs.process_run(rid)
    assert db.execute("SELECT count(*) FROM images").fetchone() == (0,)
    assert db.execute("SELECT processed_count FROM ingestion_runs").fetchone() == (0,)


def test_manifest_rollback(batch, db):
    _, submit, store, _ = batch
    db.execute("ALTER TABLE ingestion_inputs ADD CHECK (position < 1)")
    assert submit().status_code == 503
    assert db.execute("SELECT count(*) FROM ingestion_runs").fetchone() == (0,)
    assert store.delete.call_count == 3


def test_recover_failed_submission(batch, db):
    from src.resume import resume

    _, submit, _, publish = batch
    publish.side_effect = OperationalError("offline")
    rid = submit().json()["detail"]["run_id"]
    publish.side_effect = jobs.process_run
    resume(rid)
    assert db.execute("SELECT processed_count FROM ingestion_runs").fetchone() == (3,)
    with pytest.raises(ValueError):
        resume(rid)
