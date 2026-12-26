"""Local demo roles. Configure both keys to protect all application routes."""

import os
import secrets
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from pgvector.psycopg import register_vector
from starlette.concurrency import run_in_threadpool
from src.catalog import nearest, encoder
from src.database import get_connection

router = APIRouter()


def audit(actor, method, route, status):
    with get_connection() as c:
        c.execute(
            "INSERT INTO access_log(actor,method,route,status) VALUES (%s,%s,%s,%s)",
            (actor, method, route, status),
        )


async def guard(request, call_next):
    keys = {
        role: os.getenv("DF_" + role.upper() + "_KEY", "")
        for role in ("reader", "editor")
    }
    if not any(keys.values()):
        return await call_next(request)
    if min(map(len, keys.values())) < 24 or len(set(keys.values())) < 2:
        return JSONResponse({"detail": "Invalid role configuration"}, 503)
    token = request.headers.get("X-API-Key", "").encode()
    actor = next(
        (
            role
            for role, key in keys.items()
            if secrets.compare_digest(token, key.encode())
        ),
        "anonymous",
    )
    status = 500
    try:
        if actor == "anonymous":
            response = JSONResponse({"detail": "Key required"}, 401)
        elif actor == "reader" and request.method not in ("GET", "HEAD"):
            response = JSONResponse({"detail": "Editor required"}, 403)
        else:
            response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = getattr(request.scope.get("route"), "path", request.url.path[:200])
        await run_in_threadpool(audit, actor, request.method, route, status)


@router.post("/runs/{run_id}/index", status_code=202)
def queue_index(run_id: int):
    from src.tasks import build_index

    with get_connection() as c:
        if not c.execute(
            """SELECT 1 FROM ingestion_runs r JOIN images i ON i.run_id=r.id
            WHERE r.id=%s AND r.status IN ('completed','completed_with_errors')
            AND i.bucket=%s LIMIT 1""",
            (run_id, os.environ["MINIO_BUCKET"]),
        ).fetchone():
            raise HTTPException(409, "Need a completed run with stored images")
    task = build_index.delay(run_id)
    return {"task": task.id, "model": encoder()}


@router.get("/runs/{run_id}/similar/{image_id}")
def similar(run_id: int, image_id: int, k: int = Query(5, ge=1, le=50)):
    with get_connection() as c:
        register_vector(c)
        result = nearest(c, run_id, image_id, k)
        if result is None:
            raise HTTPException(404, "No indexed image in this run")
        return {"model": encoder(), "matches": result}


@router.post("/runs/{run_id}/publish")
def publish(run_id: int):
    with get_connection() as c:
        c.execute(
            """INSERT INTO snapshots(run_id,manifest)
            SELECT r.id,jsonb_agg(jsonb_build_object('filename',i.filename,'sha256',i.sha256,
            'bucket',i.bucket,'key',i.object_key) ORDER BY i.filename)
            FROM ingestion_runs r JOIN images i ON i.run_id=r.id
            WHERE r.id=%s AND r.status IN ('completed','completed_with_errors')
            GROUP BY r.id ON CONFLICT DO NOTHING""",
            (run_id,),
        )
        return snapshot(run_id, c)


def snapshot(run_id, c):
    row = c.execute(
        "SELECT published_at,manifest FROM snapshots WHERE run_id=%s", (run_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "No published version")
    return dict(version=run_id, published_at=row[0], files=row[1])


@router.get("/versions/{run_id}")
def version(run_id: int):
    with get_connection() as c:
        return snapshot(run_id, c)
