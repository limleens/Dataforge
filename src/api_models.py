"""Public response fields for the read-only API."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class Health(BaseModel):
    status: Literal["ok"]


class Dataset(BaseModel):
    id: int
    name: str


class Run(BaseModel):
    id: int
    dataset_id: int
    created_at: datetime
    image_count: int
    failed_file_count: int
    duplicate_count: int


class Report(Run):
    near_duplicate_count: int
    phash_threshold: int | None
    min_resolution: int
    candidate_count: int
    total_storage_bytes: int
    formats: dict[str, int]
    quality_issue_counts: dict[str, int]


class Image(BaseModel):
    id: int
    phash: str | None
    filename: str
    width: int
    height: int
    format: str
    colour_mode: str
    file_size_bytes: int
    pixel_count: int
    sha256: str
    duplicate: bool
    bucket: str | None
    object_key: str | None
    issues: list[str]


class Failure(BaseModel):
    filename: str
    reason: str


class RunStatus(Run):
    status: str
    candidate_count: int
    processed_count: int
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None


class NearDuplicate(BaseModel):
    image_id_a: int
    image_id_b: int
    filename_a: str
    filename_b: str
    distance: int
    method: str
