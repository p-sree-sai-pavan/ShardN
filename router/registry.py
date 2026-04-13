"""Live shard registry — thread-safe tracker of active database shards."""

import threading
from typing import Optional


class ShardRegistry:
    """Thread-safe registry mapping shard IDs to their configuration."""

    def __init__(self):
        self._shards: dict[int, dict] = {}
        self._lock = threading.Lock()

    def register(self, shard_id: int, config: dict) -> None:
        """Add or update a shard in the registry."""
        with self._lock:
            self._shards[shard_id] = config

    def unregister(self, shard_id: int) -> None:
        """Remove a shard from the registry."""
        with self._lock:
            self._shards.pop(shard_id, None)

    def get(self, shard_id: int) -> Optional[dict]:
        """Get config for a specific shard."""
        with self._lock:
            return self._shards.get(shard_id)

    def all(self) -> dict[int, dict]:
        """Return a snapshot of all registered shards."""
        with self._lock:
            return dict(self._shards)

    @property
    def count(self) -> int:
        """Number of active shards."""
        with self._lock:
            return len(self._shards)
