"""64-bit pHash and bounded candidate matching in ingestion order."""

import os
from collections import deque

import imagehash
from dotenv import load_dotenv
from PIL import Image

load_dotenv()
WINDOW = 128


def threshold() -> int:
    value = int(os.getenv("PHASH_MAX_DISTANCE", "5"))
    if not 0 <= value <= 64:
        raise ValueError("PHASH_MAX_DISTANCE must be between 0 and 64")
    return value


def perceptual_hash(image: Image.Image) -> str:
    return str(imagehash.phash(image, hash_size=8))


def hamming(left: str, right: str) -> int:
    return (int(left, 16) ^ int(right, 16)).bit_count()


def matches(records, maximum, *, previous=()):
    """Yield ordered ID pairs for SHA-256 representatives only."""
    recent = deque(previous, maxlen=WINDOW)
    for current_id, current_hash in records:
        for earlier_id, earlier_hash in recent:
            distance = hamming(earlier_hash, current_hash)
            if distance <= maximum:
                yield earlier_id, current_id, distance
        recent.append((current_id, current_hash))
