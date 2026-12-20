"""Private MinIO bucket operations using the S3 API."""

import os
from pathlib import Path
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from dotenv import load_dotenv

load_dotenv()


class StorageError(Exception):
    """The store cannot safely accept a write."""


class Storage:
    def __init__(self):
        self.bucket = os.environ["MINIO_BUCKET"]
        self.client = boto3.client(
            "s3", endpoint_url=os.environ["MINIO_ENDPOINT"], region_name="us-east-1",
            aws_access_key_id=os.environ["MINIO_ROOT_USER"],
            aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          connect_timeout=3, read_timeout=15, retries={"max_attempts": 1}),
        )

    def ensure_bucket(self):
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            try:
                self.client.create_bucket(Bucket=self.bucket)
            except ClientError as race:
                if race.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                    raise
        # Never change an existing policy or write into a potentially public bucket.
        try:
            self.client.get_bucket_policy(Bucket=self.bucket)
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchBucketPolicy":
                return
            raise
        raise StorageError("Expected a dedicated bucket without a policy")

    def upload(self, path: Path) -> str:
        for _ in range(4):
            key = f"images/{uuid4().hex}"
            try:
                with path.open("rb") as body:
                    self.client.put_object(Bucket=self.bucket, Key=key, Body=body,
                                           IfNoneMatch="*")
                return key
            except ClientError as exc:
                if exc.response["Error"]["Code"] not in (
                    "PreconditionFailed", "ConditionalRequestConflict"
                ):
                    raise
        raise StorageError("Object key collision")

    def retrieve(self, key: str) -> bytes:
        with self.client.get_object(Bucket=self.bucket, Key=key)["Body"] as body:
            return body.read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)
