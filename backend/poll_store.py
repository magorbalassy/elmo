# Collector polling intervals per cluster and data type (SQLite), cached in memory.
# Missing values fall back to DEFAULT_INTERVALS.

from typing import Dict

from database import connect

# Seconds; 0 = fetched once, then only on manual refresh
DEFAULT_INTERVALS: Dict[str, int] = {
    "nodes": 10,
    "pressure": 10,
    "performance": 10,
    "health": 30,
    "shards": 30,
    "tasks": 30,
    "settings": 0,
}
MAX_INTERVAL = 3600


class PollStore:

    def __init__(self):
        self._cache: Dict[str, Dict[str, int]] = {}

    def get(self, cluster_uuid: str) -> Dict[str, int]:
        if cluster_uuid not in self._cache:
            with connect() as conn:
                rows = conn.execute(
                    "SELECT data_type, seconds FROM poll_intervals WHERE cluster_uuid = ?", (cluster_uuid,)
                ).fetchall()
            stored = {r["data_type"]: r["seconds"] for r in rows if r["data_type"] in DEFAULT_INTERVALS}
            self._cache[cluster_uuid] = {**DEFAULT_INTERVALS, **stored}
        return dict(self._cache[cluster_uuid])

    def set(self, cluster_uuid: str, values: Dict[str, int]) -> Dict[str, int]:
        """Store some or all intervals (keys must be in DEFAULT_INTERVALS, 0..MAX_INTERVAL)."""
        for key, seconds in values.items():
            if key not in DEFAULT_INTERVALS:
                raise ValueError(f"Unknown data type: {key}")
            if not isinstance(seconds, int) or isinstance(seconds, bool) or not 0 <= seconds <= MAX_INTERVAL:
                raise ValueError(f"Interval of {key} must be 0..{MAX_INTERVAL} seconds")
        with connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO poll_intervals (cluster_uuid, data_type, seconds) VALUES (?, ?, ?)",
                [(cluster_uuid, k, v) for k, v in values.items()],
            )
        self._cache.pop(cluster_uuid, None)
        return self.get(cluster_uuid)

    def delete(self, cluster_uuid: str) -> None:
        with connect() as conn:
            conn.execute("DELETE FROM poll_intervals WHERE cluster_uuid = ?", (cluster_uuid,))
        self._cache.pop(cluster_uuid, None)
