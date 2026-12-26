"""Versioned visual descriptors with an optional CLIP encoder."""

import hashlib
import io
import os
from functools import lru_cache

import numpy as np
from PIL import Image, ImageOps
from pgvector import Vector
from pgvector.psycopg import register_vector

from src.database import get_connection
from src.embeddings import DIMENSIONS, upsert_vector, validated_vector
from src.storage import Storage


def encoder():
    revision = os.getenv("CLIP_REVISION")
    if revision:
        if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
            raise ValueError("Pin CLIP_REVISION to a lowercase model commit SHA")
        return "openai/clip-vit-base-patch32", revision
    return "rgb-histogram", "1"


@lru_cache(maxsize=1)
def load_clip(name, revision):
    from transformers import CLIPImageProcessor, CLIPVisionModelWithProjection

    return (
        CLIPImageProcessor.from_pretrained(name, revision=revision),
        CLIPVisionModelWithProjection.from_pretrained(name, revision=revision).eval(),
    )


def unit(raw):
    v = validated_vector(raw).to_numpy()
    norm = np.linalg.norm(v)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("Invalid norm")
    return v / norm


def describe(data):
    name, rev = encoder()
    with Image.open(io.BytesIO(data)) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        if name == "rgb-histogram":
            pixels = np.asarray(image.resize((96, 96)), dtype=np.int32) // 32
            bins = pixels.reshape(-1, 3) @ [64, 8, 1]
            return unit(np.bincount(bins, minlength=DIMENSIONS))
        import torch

        processor, model = load_clip(name, rev)
        with torch.inference_mode():
            return unit(
                model(**processor(images=image, return_tensors="pt"))
                .image_embeds[0]
                .numpy()
            )


def save(c, image_id, features):
    upsert_vector(c, image_id, *encoder(), Vector(unit(features)))


def index_run(run_id):
    store = Storage()
    with get_connection() as c:
        register_vector(c)
        rows = c.execute(
            """SELECT i.id,i.object_key,i.sha256 FROM images i
            JOIN ingestion_runs r ON r.id=i.run_id
            WHERE r.status IN ('completed','completed_with_errors') AND i.run_id=%s
            AND i.bucket=%s AND NOT EXISTS (SELECT 1 FROM image_embeddings e
            WHERE e.image_id=i.id AND e.model_name=%s AND e.model_version=%s)""",
            (run_id, store.bucket, *encoder()),
        ).fetchall()
        c.commit()
        for image_id, key, digest in rows:
            data = store.retrieve(key)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("Stored bytes changed")
            save(c, image_id, describe(data))
            c.commit()
    return len(rows)


def nearest(c, run_id, image_id, k):
    model, version = encoder()
    source = c.execute(
        """SELECT e.embedding FROM image_embeddings e JOIN images i ON i.id=e.image_id
        WHERE i.run_id=%s AND i.id=%s AND e.model_name=%s AND e.model_version=%s
          AND vector_norm(e.embedding) > 0""",
        (run_id, image_id, model, version),
    ).fetchone()
    if not source:
        return None
    matches = c.execute(
        """SELECT i.id,i.filename,1-(e.embedding <=> %s) AS score
        FROM image_embeddings e JOIN images i ON i.id=e.image_id
        WHERE i.run_id=%s AND i.id<>%s AND e.model_name=%s AND e.model_version=%s
          AND vector_norm(e.embedding) > 0
        ORDER BY score DESC,i.id LIMIT %s""",
        (source[0], run_id, image_id, model, version, k),
    )
    return [dict(image_id=i, filename=f, similarity=s) for i, f, s in matches]
