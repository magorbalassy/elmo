# History settings per cluster (SQLite, cached): compression and how many hours each resolution is kept.
# "*" holds the defaults; a cluster without its own row gets a copy of them when first used.

import threading
from typing import Any, Dict

from database import connect

DEFAULTS = "*"
FIELDS = ("compress", "full_hours", "minute_hours", "five_hours")
# hours: (min, max)
LIMITS = {"full_hours": (1, 7 * 24), "minute_hours": (0, 30 * 24), "five_hours": (0, 90 * 24)}


class HistorySettingsStore:

    def __init__(self):
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, cluster_uuid: str) -> Dict[str, Any]:
        with self._lock:
            if cluster_uuid not in self._cache:
                with connect() as conn:
                    row = conn.execute("SELECT * FROM history_settings WHERE cluster_uuid = ?", (cluster_uuid,)).fetchone()
                    if not row:
                        row = conn.execute("SELECT * FROM history_settings WHERE cluster_uuid = ?", (DEFAULTS,)).fetchone()
                        conn.execute(
                            "INSERT INTO history_settings (cluster_uuid, compress, full_hours, minute_hours, five_hours) "
                            "VALUES (?, ?, ?, ?, ?)", (cluster_uuid, *(row[f] for f in FIELDS)))
                self._cache[cluster_uuid] = {"compress": bool(row["compress"]),
                                             **{f: row[f] for f in FIELDS if f != "compress"}}
            return dict(self._cache[cluster_uuid])

    def set(self, cluster_uuid: str, values: Dict[str, Any]) -> Dict[str, Any]:
        """Change some or all fields (hours within LIMITS, compress true / false)."""
        current = self.get(cluster_uuid)
        for key, value in values.items():
            if key == "compress":
                if not isinstance(value, bool):
                    raise ValueError("compress must be true or false")
            elif key in LIMITS:
                low, high = LIMITS[key]
                if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                    raise ValueError(f"{key} must be {low}..{high}")
            else:
                raise ValueError(f"Unknown setting: {key}")
        merged = {**current, **values}
        with connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO history_settings (cluster_uuid, compress, full_hours, minute_hours, five_hours) "
                "VALUES (?, ?, ?, ?, ?)", (cluster_uuid, int(merged["compress"]), merged["full_hours"],
                                           merged["minute_hours"], merged["five_hours"]))
        with self._lock:
            self._cache.pop(cluster_uuid, None)
        return self.get(cluster_uuid)

    def delete(self, cluster_uuid: str) -> None:
        with connect() as conn:
            conn.execute("DELETE FROM history_settings WHERE cluster_uuid = ?", (cluster_uuid,))
        with self._lock:
            self._cache.pop(cluster_uuid, None)
