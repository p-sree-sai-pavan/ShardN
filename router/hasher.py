"""Deterministic key-hash based shard routing."""

import hashlib


def get_shard_id(key, total_shards: int) -> int:
    """Map any key to a shard index via MD5 for uniform distribution.

    Returns a value in [0, total_shards).
    """
    digest = hashlib.md5(str(key).encode("utf-8")).hexdigest()
    return int(digest, 16) % total_shards
