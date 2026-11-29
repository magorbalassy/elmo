# Background polling settings per cluster and data type (SQLite), cached in memory: interval and on / off,
# plus an on / off for the whole cluster. Missing values fall back to the defaults (interval: DEFAULT_INTERVALS,
# on / off: on).

from typing import Any, Dict, Optional

from database import connect

# Seconds; None = auto (by shard count, see auto_interval)
DEFAULT_INTERVALS: Dict[str, Optional[int]] = {
    "nodes": 10,
    "pressure": 10,
    "performance": 10,
    "health": 30,
    "shards": None,
    "indices": None,
    "index_stats": None,
    "tasks": 30,
    "pending_tasks": 30,
    "settings": 300,
    "advisor": 300,
    "ingest": 30,
    "snapshots": 1800,
    "jobs": 60,
}
MIN_INTERVAL = 5
MAX_INTERVAL = 3600
# Data types whose answer grows with the number of shards / indices: auto interval unless set by hand
AUTO_TYPES = {k for k, v in DEFAULT_INTERVALS.items() if v is None}
# Key of the whole cluster's on / off in poll_enabled
ALL = "*"
# Auto interval by shard count: under 2,000 -> 30s, 2,000-10,000 -> 60s, over 10,000 -> 120s


def auto_interval(shard_count: Optional[int]) -> int:
    """Auto polling interval by shard count (unknown count: the shortest)."""
    if shard_count is None or shard_count < 2000:
        return 30
    return 60 if shard_count <= 10000 else 120


class PollStore:

    def __init__(self):
        self._cache: Dict[str, Dict[str, Any]] = {}

    def _load(self, cluster_uuid: str) -> Dict[str, Any]:
        if cluster_uuid not in self._cache:
            with connect() as conn:
                rows = conn.execute(
                    "SELECT data_type, seconds FROM poll_intervals WHERE cluster_uuid = ?", (cluster_uuid,)
                ).fetchall()
                flags = conn.execute(
                    "SELECT data_type, enabled FROM poll_enabled WHERE cluster_uuid = ?", (cluster_uuid,)
                ).fetchall()
            # 0 was "manual refresh only" before polling could be turned off (migrated to off): default interval
            stored = {r["data_type"]: r["seconds"] for r in rows if r["data_type"] in DEFAULT_INTERVALS and r["seconds"]}
            enabled = {r["data_type"]: bool(r["enabled"]) for r in flags}
            self._cache[cluster_uuid] = {
                "intervals": {**DEFAULT_INTERVALS, **stored},
                "enabled": {k: enabled.get(k, True) for k in DEFAULT_INTERVALS},
                "all": enabled.get(ALL, True),
            }
        return self._cache[cluster_uuid]

    def get(self, cluster_uuid: str) -> Dict[str, Optional[int]]:
        """Interval per data type (None = auto)."""
        return dict(self._load(cluster_uuid)["intervals"])

    def get_enabled(self, cluster_uuid: str) -> Dict[str, Any]:
        """{"all": cluster on / off, "types": data type -> on / off}."""
        loaded = self._load(cluster_uuid)
        return {"all": loaded["all"], "types": dict(loaded["enabled"])}

    def is_polled(self, cluster_uuid: str, data_type: str) -> bool:
        """Polled in the background: the cluster and the data type are on."""
        loaded = self._load(cluster_uuid)
        return loaded["all"] and loaded["enabled"].get(data_type, False)

    def set(self, cluster_uuid: str, values: Dict[str, Optional[int]]) -> Dict[str, Optional[int]]:
        """Store some or all intervals (keys must be in DEFAULT_INTERVALS, MIN_INTERVAL..MAX_INTERVAL;
        None = back to auto, AUTO_TYPES only)."""
        for key, seconds in values.items():
            if key not in DEFAULT_INTERVALS:
                raise ValueError(f"Unknown data type: {key}")
            if seconds is None and key in AUTO_TYPES:
                continue
            if not isinstance(seconds, int) or isinstance(seconds, bool) or not MIN_INTERVAL <= seconds <= MAX_INTERVAL:
                raise ValueError(f"Interval of {key} must be {MIN_INTERVAL}..{MAX_INTERVAL} seconds")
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

    def set_enabled(self, cluster_uuid: str, all_types: Optional[bool], types: Dict[str, bool]) -> Dict[str, Any]:
        """Turn the whole cluster (`all_types`, None = unchanged) and / or data types on or off."""
        for key, value in types.items():
            if key not in DEFAULT_INTERVALS:
                raise ValueError(f"Unknown data type: {key}")
            if not isinstance(value, bool):
                raise ValueError(f"On / off of {key} must be true or false")
        if all_types is not None and not isinstance(all_types, bool):
            raise ValueError("On / off of the cluster must be true or false")
        rows = [(cluster_uuid, k, int(v)) for k, v in types.items()]
        if all_types is not None:
            rows.append((cluster_uuid, ALL, int(all_types)))
        with connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO poll_enabled (cluster_uuid, data_type, enabled) VALUES (?, ?, ?)", rows)
        self._cache.pop(cluster_uuid, None)
        return self.get_enabled(cluster_uuid)

    def delete(self, cluster_uuid: str) -> None:
        with connect() as conn:
            conn.execute("DELETE FROM poll_intervals WHERE cluster_uuid = ?", (cluster_uuid,))
            conn.execute("DELETE FROM poll_enabled WHERE cluster_uuid = ?", (cluster_uuid,))
        self._cache.pop(cluster_uuid, None)
