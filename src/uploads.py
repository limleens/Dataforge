"""Bounded synchronous and queued multipart ingestion."""

import logging
from dataclasses import replace
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import Annotated

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from fastapi.routing import APIRoute
from pydantic import BaseModel

from src.ingestion import PixelLimitExceeded
from src.limits import MAX_BYTES, MAX_FILES, MAX_PIXELS
from src.jobs import queue_run
from src.persistence import save_report
from src.reporting import analyze_dataset
from src.storage import Storage, StorageError

logger = logging.getLogger(__name__)


class UploadRoute(APIRoute):
    """Reject unbounded requests before multipart spooling."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def bounded(request: Request):
            length = request.headers.get("content-length", "")
            if not length.isdecimal() or "transfer-encoding" in request.headers:
                raise HTTPException(411, "Content-Length required")
            if len(length) > 12 or int(length) > MAX_FILES * MAX_BYTES + 1024 * 1024:
                raise HTTPException(413, "Request too large")
            return await handler(request)

        return bounded


router = APIRouter(route_class=UploadRoute)


class UploadResult(BaseModel):
    run_id: int
    image_count: int


def _copy_files(files, directory):
    names = {}
    for index, upload in enumerate(files):
        name = upload.filename
        if (not name or len(name) > 255 or name in names.values()
                or any(ord(c) < 32 for c in name)):
            raise HTTPException(422, "Expected distinct valid filenames")
        if upload.size is None or upload.size > MAX_BYTES:
            raise HTTPException(413, "File too large")
        # A fixed candidate extension lets Pillow identify the actual format.
        path = directory / f"{index:04}.png"
        names[path.name] = name
        with path.open("wb") as output:
            copyfileobj(upload.file, output)
    return names


def _stage(files, directory):
    names = _copy_files(files, directory)
    try:
        report = analyze_dataset(directory, max_pixels=MAX_PIXELS)
    except PixelLimitExceeded:
        raise HTTPException(413, "Image exceeds pixel limit") from None
    if report.failed_files:
        raise HTTPException(422, "Batch contains an invalid image")
    paths = {name: directory / staged for staged, name in names.items()}
    images = [replace(img, filename=names[img.filename]) for img in report.images]
    return replace(report, images=images, dataset_directory="upload"), paths


def _store(report, paths, dataset_name):
    objects = {}
    try:
        store = Storage()
        store.ensure_bucket()
        for name, path in paths.items():
            objects[name] = (store.bucket, store.upload(path))
        if report is None:
            return queue_run(dataset_name, objects)
        return save_report(report, dataset_name, objects=objects)
    except Exception:
        for _, key in objects.values():
            try:
                store.delete(key)
            except Exception:
                logger.warning("Failed to clean up upload %s", key)
        raise


@router.post("/datasets/upload", status_code=201, response_model=UploadResult)
def upload_dataset(dataset_name: Annotated[str, Form(min_length=1, max_length=255)],
                   files: list[UploadFile]):
    _validate(dataset_name, files)
    return _accept(dataset_name, files, background=False)


def _validate(dataset_name, files):
    if not dataset_name.strip() or "\x00" in dataset_name:
        raise HTTPException(422, "Invalid dataset name")
    if len(files) > MAX_FILES:
        raise HTTPException(413, "Too many files")


def _accept(dataset_name, files, background):
    try:
        with TemporaryDirectory() as directory:
            if background:
                names = _copy_files(files, Path(directory))
                paths = {name: Path(directory) / staged for staged, name in names.items()}
                return _store(None, paths, dataset_name)
            report, paths = _stage(files, Path(directory))
            run_id = _store(report, paths, dataset_name)
            return UploadResult(run_id=run_id, image_count=report.image_count)
    except (StorageError, BotoCoreError, ClientError, psycopg.Error, KeyError, OSError, ValueError):
        raise HTTPException(503, "Upload service unavailable") from None


class Accepted(BaseModel):
    run_id: int


@router.post("/datasets/upload/async", status_code=202, response_model=Accepted)
def upload_async(dataset_name: Annotated[str, Form(min_length=1, max_length=255)],
                 files: list[UploadFile]):
    from src.jobs import mark_failed
    from src.tasks import ingest

    _validate(dataset_name, files)
    run_id = _accept(dataset_name, files, background=True)
    try:
        ingest.delay(run_id)
    except Exception:
        logger.error('{"event":"submission_failed","run_id":%d}', run_id)
        try:
            mark_failed(run_id, "broker")
        except psycopg.Error:
            logger.error('{"event":"failure_update_unavailable","run_id":%d}', run_id)
        raise HTTPException(503, {"run_id": run_id, "error": "Submission failed"}) from None
    return Accepted(run_id=run_id)
