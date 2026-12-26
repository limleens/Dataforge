"""One late-acknowledged Celery task per run."""

import json
import logging
import os

import psycopg
from botocore.exceptions import ClientError, HTTPClientError
from botocore.exceptions import ConnectionError as StorageConnectionError
from celery import Celery

from src.jobs import mark_failed, process_run

app = Celery("dataforge", broker=os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0"))
app.conf.update(
    task_default_queue=os.getenv("CELERY_TASK_DEFAULT_QUEUE", "dataforge"),
    task_ignore_result=True, task_acks_late=True, task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1, task_publish_retry=False,
    broker_transport_options={"visibility_timeout": 900, "socket_connect_timeout": 3,
                              "socket_timeout": 5, "max_retries": 0},
)
logger = logging.getLogger(__name__)


@app.task(bind=True, max_retries=3)
def ingest(self, run_id):
    attempt = self.request.retries
    fields = {"run_id": run_id, "attempt": attempt}
    try:
        process_run(run_id)
    except Exception as exc:
        transient = isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError,
                                     OSError, HTTPClientError, StorageConnectionError))
        if isinstance(exc, ClientError):
            transient = exc.response["ResponseMetadata"]["HTTPStatusCode"] in (408, 429) or (
                exc.response["ResponseMetadata"]["HTTPStatusCode"] >= 500)
        fields["error"] = type(exc).__name__
        if transient and attempt < self.max_retries:
            logger.warning(json.dumps(dict(fields, event="retry")))
            raise self.retry(countdown=2 ** (attempt + 1)) from None
        logger.error(json.dumps(dict(fields, event="failed")))
        try:
            mark_failed(run_id, "infrastructure" if transient else "processing")
        except psycopg.Error:
            logger.error(json.dumps(dict(fields, event="failure_update_unavailable")))
        raise RuntimeError("Ingestion failed") from None
    logger.info(json.dumps(dict(fields, event="task_finished")))


@app.task
def build_index(run_id):
    from src.catalog import index_run
    return index_run(run_id)
