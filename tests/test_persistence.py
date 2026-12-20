"""Opt-in integration tests against disposable PostgreSQL databases."""

import json

import psycopg
import pytest
from PIL import Image
from psycopg import sql

from main import main
from src.persistence import save_report
from src.reporting import analyze_dataset


@pytest.fixture
def report(tmp_path):
    Image.new("RGB", (8, 10)).save(tmp_path / "a.png")
    (tmp_path / "bad.png").write_bytes(b"invalid")
    return analyze_dataset(tmp_path)


def test_persist_report(db, report):
    run = save_report(report, "Alice's dataset")
    assert db.execute(
        """SELECT name, dataset_directory, min_resolution, candidate_count,
                  image_count, total_storage_bytes, duplicate_count, failed_file_count,
                  formats, quality_issue_counts
           FROM datasets d JOIN ingestion_runs r ON d.id = r.dataset_id WHERE r.id = %s""",
        (run,),
    ).fetchone() == ("Alice's dataset", report.dataset_directory, 64, 2, 1,
                     report.total_storage_bytes, 0, 1, {"PNG": 1}, {"low_resolution": 1})
    img = report.images[0]
    assert db.execute(
        """SELECT filename, width, height, format, colour_mode, file_size_bytes,
                  pixel_count, sha256, duplicate, issue
           FROM images JOIN quality_issues USING (run_id, filename) WHERE run_id = %s""",
        (run,),
    ).fetchall() == [("a.png", 8, 10, "PNG", "RGB", img.file_size_bytes,
                      80, img.sha256, False, "low_resolution")]
    failure = report.failed_files[0]
    assert db.execute(
        "SELECT filename, reason, message FROM ingestion_failures WHERE run_id = %s", (run,)
    ).fetchall() == [("bad.png", failure.reason, failure.message)]


def test_repeat_run(db, report):
    first = save_report(report, "photos")
    second = save_report(report, "photos")
    assert first != second
    assert db.execute("SELECT count(*) FROM datasets").fetchone() == (1,)
    assert db.execute(
        """SELECT r.id FROM ingestion_runs r JOIN images i ON i.run_id = r.id
           JOIN datasets d ON d.id = r.dataset_id WHERE d.name = 'photos' ORDER BY r.id"""
    ).fetchall() == [(first,), (second,)]


def test_duplicate_files_via_cli(db, tmp_path):
    Image.new("RGB", (100, 100)).save(tmp_path / "a.png")
    (tmp_path / "b.png").write_bytes((tmp_path / "a.png").read_bytes())
    output = tmp_path / "report.json"
    assert main([str(tmp_path), "--dataset-name", "photos", "--output", str(output)]) == 0
    digest = json.loads(output.read_text(encoding="utf-8"))["images"][0]["sha256"]
    assert db.execute(
        "SELECT filename, sha256, duplicate FROM images ORDER BY filename"
    ).fetchall() == [("a.png", digest, False), ("b.png", digest, True)]


def test_rollback_on_final_batch_error(db, report):
    report.failed_files.append(report.failed_files[0])
    with pytest.raises(psycopg.errors.UniqueViolation):
        save_report(report, "rollback")
    for table in ("datasets", "ingestion_runs", "images", "quality_issues", "ingestion_failures"):
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        assert db.execute(query).fetchone() == (0,)


def test_cli_keeps_json_on_database_error(db, tmp_path, capsys):
    db.execute("ALTER TABLE ingestion_runs ADD CHECK (candidate_count > 0)")
    output = tmp_path / "report.json"
    with pytest.raises(SystemExit) as exc:
        main([str(tmp_path), "--dataset-name", "empty", "--output", str(output)])
    assert exc.value.code == 2
    assert "Database save failed" in capsys.readouterr().err
    assert json.loads(output.read_text(encoding="utf-8"))["candidate_count"] == 0
    assert db.execute("SELECT count(*) FROM datasets").fetchone() == (0,)
