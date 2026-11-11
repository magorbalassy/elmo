# Collector polling intervals per cluster and data type (SQLite), cached in memory.
# Missing values fall back to DEFAULT_INTERVALS.

from typing import Dict, Optional

from database import connect

# Seconds; 0 = fetched once, then only on manual refresh; None = auto (by shard count, see auto_interval)
DEFAULT_INTERVALS: Dict[str, Optional[int]] = {
    "nodes": 10,
    "pressure": 10,
    "performance": 10,
    "health": 30,
    "shards": None,
    "indices": None,
    "index_stats": None,
    "tasks": 30,
    "settings": 0,
}
MAX_INTERVAL = 3600
# Data types whose answer grows with the number of shards / indices: auto interval unless set by hand
AUTO_TYPES = {k for k, v in DEFAULT_INTERVALS.items() if v is None}
# Auto interval by shard count: under 2,000 -> 30s, 2,000-10,000 -> 60s, over 10,000 -> 120s


def auto_interval(shard_count: Optional[int]) -> int:
    """Auto polling interval by shard count (unknown count: the shortest)."""
    if shard_count is None or shard_count < 2000:
        return 30
    return 60 if shard_count <= 10000 else 120


class PollStore:

    def __init__(self):
        self._cache: Dict[str, Dict[str, Optional[int]]] = {}

    def get(self, cluster_uuid: str) -> Dict[str, Optional[int]]:
        if cluster_uuid not in self._cache:
            with connect() as conn:
                rows = conn.execute(
                    "SELECT data_type, seconds FROM poll_intervals WHERE cluster_uuid = ?", (cluster_uuid,)
                ).fetchall()
            stored = {r["data_type"]: r["seconds"] for r in rows if r["data_type"] in DEFAULT_INTERVALS}
            self._cache[cluster_uuid] = {**DEFAULT_INTERVALS, **stored}
        return dict(self._cache[cluster_uuid])

    def set(self, cluster_uuid: str, values: Dict[str, Optional[int]]) -> Dict[str, Optional[int]]:
        """Store some or all intervals (keys must be in DEFAULT_INTERVALS, 0..MAX_INTERVAL;
        None = back to auto, AUTO_TYPES only)."""
        for key, seconds in values.items():
            if key not in DEFAULT_INTERVALS:
                raise ValueError(f"Unknown data type: {key}")
            if seconds is None and key in AUTO_TYPES:
                continue
            if not isinstance(seconds, int) or isinstance(seconds, bool) or not 0 <= seconds <= MAX_INTERVAL:
                raise ValueError(f"Interval of {key} must be 0..{MAX_INTERVAL} seconds")
        with connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO poll_intervals (cluster_uuid, data_type, seconds) VALUES (?, ?, ?)",
                [(cluster_uuid, k, v) for k, v in values.items() if v is not None],
            )
            conn.executemany(
                "DELETE FROM poll_intervals WHERE cluster_uuid = ? AND data_type = ?",
                [(cluster_uuid, k) for k, v in values.items() if v is None],
            )
        self._cache.pop(cluster_uuid, None)
        return self.get(cluster_uuid)

    def delete(self, cluster_uuid: str) -> None:
        with connect() as conn:
            conn.execute("DELETE FROM poll_intervals WHERE cluster_uuid = ?", (cluster_uuid,))
        self._cache.pop(cluster_uuid, None)
