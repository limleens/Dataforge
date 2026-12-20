"""Multipart tests with mocked storage and a disposable MinIO instance."""

import os
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

import psycopg
import pytest
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from PIL import Image

from src import storage, uploads
from src.api import app
from src.persistence import save_report
from src.reporting import analyze_dataset


@pytest.fixture
def client():
    with TestClient(app) as http:
        yield http


@pytest.fixture
def png():
    buf = BytesIO()
    Image.new("RGB", (12, 10)).save(buf, format="PNG")
    return buf.getvalue()


def post(client, *parts):
    return client.post("/datasets/upload", data={"dataset_name": "photos"},
                       files=[("files", (name, data, "image/png")) for name, data in parts])


@pytest.fixture
def store(monkeypatch):
    result = Mock(bucket="test")
    result.upload.side_effect = ["first", "second"]
    monkeypatch.setattr(uploads, "Storage", lambda: result)
    return result


def test_upload(client, db, store, png):
    response = post(client, ("../original.png", png), ("copy.png", png))
    assert response.status_code == 201
    assert response.json()["image_count"] == 2
    run = response.json()["run_id"]
    rows = client.get(f"/runs/{run}/images").json()
    assert [(r["filename"], r["bucket"], r["object_key"], r["duplicate"]) for r in sorted(rows, key=lambda row: row["filename"])] == [
        ("../original.png", "test", "first", False), ("copy.png", "test", "second", True)]
    assert rows[0]["issues"] == ["low_resolution"]
    store.delete.assert_not_called()


def test_reject_batch_before_writes(client, store, png, monkeypatch):
    assert post(client, ("ok", png), ("bad", b"broken")).status_code == 422
    assert post(client, ("a", png), ("a", png)).status_code == 422
    assert post(client, *((str(i), png) for i in range(11))).status_code == 413
    assert post(client, ("large", b"x" * (uploads.MAX_BYTES + 1))).status_code == 413
    monkeypatch.setattr(uploads, "MAX_PIXELS", 119)
    assert post(client, ("wide", png)).status_code == 413
    store.ensure_bucket.assert_not_called()


@pytest.mark.parametrize("route", ["/datasets/upload", "/datasets/upload/async"])
def test_blank_dataset_name_rejected_before_storage(client, store, png, route):
    response = client.post(route, data={"dataset_name": "  "}, files={"files": ("ok.png", png)})
    assert response.status_code == 422
    store.ensure_bucket.assert_not_called()


def test_storage_failure(client, store, png):
    store.upload.side_effect = ["first", storage.StorageError("private")]
    result = post(client, ("a", png), ("b", png))
    assert result.status_code == 503 and "private" not in result.text
    store.delete.assert_called_once_with("first")


def test_database_failure(client, store, png, monkeypatch):
    save = Mock(side_effect=psycopg.OperationalError("private"))
    monkeypatch.setattr(uploads, "save_report", save)
    store.delete.side_effect = [OSError("private"), None]
    result = post(client, ("a", png), ("b", png))
    assert result.status_code == 503 and "private" not in result.text
    assert [c.args[0] for c in store.delete.call_args_list] == ["first", "second"]


def test_collision(tmp_path, monkeypatch):
    backend = Mock()
    monkeypatch.setattr(storage.boto3, "client", lambda *a, **kw: backend)
    for key in ("ROOT_USER", "ROOT_PASSWORD", "BUCKET", "ENDPOINT"):
        monkeypatch.setenv("MINIO_" + key, "test")
    backend.put_object.side_effect = [
        ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject"), {}]
    path = tmp_path / "original"
    path.write_bytes(b"data")
    key = storage.Storage().upload(path)
    first, second = backend.put_object.call_args_list
    assert first.kwargs["Key"] != key == second.kwargs["Key"]
    assert first.kwargs["IfNoneMatch"] == second.kwargs["IfNoneMatch"] == "*"


def test_migration_preserves_rows(db, tmp_path, png):
    (tmp_path / "image.png").write_bytes(png)
    save_report(analyze_dataset(tmp_path), "old")
    db.execute("ALTER TABLE images DROP COLUMN bucket, DROP COLUMN object_key")
    migration = Path(__file__).resolve().parents[1] / "sql/001_image_storage.sql"
    for _ in range(2):
        db.execute(migration.read_text())
    assert db.execute("SELECT filename, bucket, object_key FROM images").fetchall() == [
        ("image.png", None, None)]


def test_real_minio(db, client, png, monkeypatch, tmp_path):
    bucket = "dataforge-test-" + uuid4().hex
    monkeypatch.setenv("MINIO_BUCKET", bucket)
    backend = storage.Storage()
    backend.ensure_bucket()
    try:
        result = post(client, ("photo.png", png))
        assert result.status_code == 201
        key, = db.execute("SELECT object_key FROM images").fetchone()
        assert backend.retrieve(key) == png
        anonymous = storage.boto3.client(
            "s3", endpoint_url=os.environ["MINIO_ENDPOINT"], region_name="us-east-1",
            config=Config(signature_version=UNSIGNED))
        with pytest.raises(ClientError) as denied:
            anonymous.get_object(Bucket=bucket, Key=key)
        assert denied.value.response["ResponseMetadata"]["HTTPStatusCode"] == 403
        path = tmp_path / "other"
        path.write_bytes(b"different")
        with monkeypatch.context() as patch:
            patch.setattr(storage, "uuid4", Mock(side_effect=[UUID(key.split("/")[1]), uuid4()]))
            other = backend.upload(path)
        assert other != key and backend.retrieve(key) == png
        backend.delete(other)
        db.execute("ALTER TABLE images ADD CHECK (filename <> 'blocked.png')")
        assert post(client, ("blocked.png", png)).status_code == 503
        assert db.execute("SELECT count(*) FROM ingestion_runs").fetchone() == (1,)
        assert backend.client.list_objects_v2(Bucket=bucket)["KeyCount"] == 1
        assert backend.retrieve(key) == png
        backend.delete(key)
        assert backend.client.list_objects_v2(Bucket=bucket)["KeyCount"] == 0
    finally:
        for obj in backend.client.list_objects_v2(Bucket=bucket).get("Contents", []):
            backend.delete(obj["Key"])
        backend.client.delete_bucket(Bucket=bucket)
