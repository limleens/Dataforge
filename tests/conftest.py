"""Keep tests independent of the developer's .env and Compose project."""

import os
import secrets
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
# Unit tests must never inherit a local service connection, even from the shell.
for key in list(os.environ):
    if key in ("DF_READER_KEY","DF_EDITOR_KEY","CLIP_REVISION"):
        del os.environ[key]
    if key.startswith(("POSTGRES_", "MINIO_")):
        del os.environ[key]
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ["CELERY_BROKER_URL"] = "memory://"
os.environ["PHASH_MAX_DISTANCE"] = "5"


def pytest_collection_modifyitems(items):
    # Include indirect users, e.g. tests that request the batch or run fixture.
    for item in items:
        if "db" in item.fixturenames:
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def services():
    project = "dataforge-test-" + uuid4().hex
    command = ["docker", "compose", "-p", project, "-f", "compose.test.yaml"]
    env = dict(os.environ, COMPOSE_DISABLE_ENV_FILE="1",
               TEST_PG_PASSWORD=secrets.token_hex(24),
               TEST_MINIO_PASSWORD=secrets.token_hex(24))

    def compose(*args, capture=False):
        return subprocess.run(
            [*command, *args], cwd=ROOT, env=env, check=True, text=True,
            stdout=subprocess.PIPE if capture else None,
        )

    def port(service, internal):
        address = compose("port", service, internal, capture=True).stdout.strip()
        return address.rsplit(":", 1)[1]

    try:
        compose("up", "-d", "--build", "--wait", "--wait-timeout", "90")
        endpoint = "http://127.0.0.1:" + port("minio", "9000")
        # The scratch MinIO image has no shell or curl for a container health check.
        for _ in range(30):
            try:
                with urlopen(endpoint + "/minio/health/ready", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                pass
            time.sleep(1)
        else:
            pytest.fail("Temporary MinIO did not become ready")
        yield {
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": port("postgres", "5432"),
            "POSTGRES_USER": "dataforge_test",
            "POSTGRES_DB": "postgres",
            "POSTGRES_PASSWORD": env["TEST_PG_PASSWORD"],
            "MINIO_ENDPOINT": endpoint,
            "MINIO_ROOT_USER": "dataforge_test",
            "MINIO_ROOT_PASSWORD": env["TEST_MINIO_PASSWORD"],
            "MINIO_BUCKET": project,
        }
    finally:
        compose("down")


@pytest.fixture
def db(monkeypatch, services):
    from src.database import get_connection

    for key, value in services.items():
        monkeypatch.setenv(key, value)
    name = "dataforge_test_" + uuid4().hex
    identifier = sql.Identifier(name)
    with get_connection() as admin:
        admin.autocommit = True
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(identifier))
        try:
            monkeypatch.setenv("POSTGRES_DB", name)
            with get_connection() as conn:
                conn.autocommit = True
                assert conn.info.dbname == name
                schema = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"
                conn.execute(schema.read_text(encoding="utf-8"))
                yield conn
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(identifier))
