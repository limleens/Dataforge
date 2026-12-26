"""Store synthetic or precomputed 512-dimensional image embeddings."""

from collections.abc import Iterable, Mapping, Set
from math import isfinite
from numbers import Real

from pgvector import Vector
from pgvector.psycopg import register_vector

from src.database import get_connection

DIMENSIONS = 512


def validated_vector(values: Iterable[float]) -> Vector:
    if isinstance(values, (str, bytes, bytearray, Mapping, Set)):
        raise ValueError("Expected an ordered sequence of numbers")
    try:
        components = list(values)
    except TypeError as exc:
        raise ValueError("Expected a sequence of numbers") from exc
    if len(components) != DIMENSIONS:
        raise ValueError(f"Expected {DIMENSIONS} components")
    if any(isinstance(x, bool) or not isinstance(x, Real) for x in components):
        raise ValueError("Embedding components must be real numbers")
    try:
        vector = Vector(components)
    except OverflowError as exc:
        raise ValueError("Embedding component outside float32 range") from exc
    # Conversion to float32 can turn a finite Python float into infinity.
    if not all(isfinite(x) for x in vector.to_list()):
        raise ValueError("Embedding components must be finite float32 values")
    return vector


def save_embedding(image_id: int, model_name: str, model_version: str,
                   embedding: Iterable[float]) -> None:
    """Insert or replace a vector, preserving the original creation time."""
    vector = validated_vector(embedding)
    with get_connection() as conn:
        register_vector(conn)
        upsert_vector(conn, image_id, model_name, model_version, vector)


def upsert_vector(conn, image_id: int, model_name: str, model_version: str, vector: Vector):
    """Write a validated vector using the caller's registered psycopg connection."""
    conn.execute("""
        INSERT INTO image_embeddings (image_id, model_name, model_version, embedding)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (image_id, model_name, model_version)
        DO UPDATE SET embedding = EXCLUDED.embedding
        WHERE image_embeddings.embedding IS DISTINCT FROM EXCLUDED.embedding
    """, (image_id, model_name, model_version, vector))


def get_embedding(image_id: int, model_name: str, model_version: str) -> list[float] | None:
    """Return the stored components, or None when the key is absent."""
    with get_connection() as conn:
        register_vector(conn)
        row = conn.execute("""
            SELECT embedding FROM image_embeddings
            WHERE image_id = %s AND model_name = %s AND model_version = %s
        """, (image_id, model_name, model_version)).fetchone()
        return row[0].to_list() if row else None


def embedding_exists(image_id: int, model_name: str, model_version: str) -> bool:
    """Check the key without transferring a vector."""
    with get_connection() as conn:
        return conn.execute("""
            SELECT EXISTS (
                SELECT 1 FROM image_embeddings
                WHERE image_id = %s AND model_name = %s AND model_version = %s
            )
        """, (image_id, model_name, model_version)).fetchone()[0]
