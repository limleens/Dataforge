"""Content hashing and exact duplicate detection."""

from hashlib import sha256
from pathlib import Path


def hash_file(path: Path) -> str:
    """Compute a SHA-256 digest with bounded read buffers."""
    digest = sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def is_duplicate(digest: str, seen: set[str]) -> bool:
    """Check whether a digest was seen and register it for later files."""
    duplicate = digest in seen
    seen.add(digest)
    return duplicate
