# Performance history on disk: SQLite in its own file (next to elmo.db, ELMO_HISTORY_DB_PATH), per cluster and kind
# (performance, pressure, ingest) one row per node / pipeline and point, in 3 resolutions:
#   0   each sample (full detail)
#   60  1-minute averages + maximums (rolled up from the samples)
#   300 5-minute averages + maximums (rolled up from the 1-minute rows)
# The rollups run continuously (once a minute), each resolution is kept as long as the cluster's history settings say
# (1-minute rows: full detail + 1-minute hours, 5-minute rows: all three), older rows are deleted then.
# Writes, rollups and cleanup run on one background thread (queue); reads open their own connection (WAL).

import logging
import math
import os
import queue
import sqlite3
import sys
import threading
import time
import zlib
from array import array
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from database import DB_PATH

logger = logging.getLogger(__name__)

HISTORY_DB_PATH = os.environ.get("ELMO_HISTORY_DB_PATH") or os.path.join(os.path.dirname(DB_PATH), "elmo-history.db")
RESOLUTIONS = (0, 60, 300)
KINDS = ("performance", "pressure", "ingest")
# rows of a minute are rolled up this many seconds after it ended (late samples)
ROLLUP_DELAY = 20
# blob flags (first byte)
COMPRESSED = 1
HAS_MAX = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS series (
    id      INTEGER PRIMARY KEY,
    cluster TEXT NOT NULL,
    kind    TEXT NOT NULL,
    entity  TEXT NOT NULL,
    name    TEXT,
    UNIQUE (cluster, kind, entity)
);
CREATE TABLE IF NOT EXISTS metric_keys (
    cluster TEXT NOT NULL,
    kind    TEXT NOT NULL,
    idx     INTEGER NOT NULL,
    key     TEXT NOT NULL,
    PRIMARY KEY (cluster, kind, idx)
);
CREATE TABLE IF NOT EXISTS samples (
    series     INTEGER NOT NULL,
    resolution INTEGER NOT NULL,
    ts         INTEGER NOT NULL,
    data       BLOB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS samples_key ON samples (series, resolution, ts);
CREATE TABLE IF NOT EXISTS usage (
    series     INTEGER NOT NULL,
    resolution INTEGER NOT NULL,
    rows       INTEGER NOT NULL,
    bytes      INTEGER NOT NULL,
    PRIMARY KEY (series, resolution)
);
CREATE TABLE IF NOT EXISTS rollups (
    cluster    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    resolution INTEGER NOT NULL,
    done       INTEGER NOT NULL,
    PRIMARY KEY (cluster, kind, resolution)
);
"""


def encode(values: array, maximums: Optional[array], compress: bool) -> bytes:
    """float32 values (+ maximums), little endian, optionally zlib compressed; first byte: flags."""
    parts = [values] + ([maximums] if maximums is not None else [])
    if sys.byteorder != "little":
        parts = [array("f", p) for p in parts]
        for p in parts:
            p.byteswap()
    raw = b"".join(p.tobytes() for p in parts)
    flags = HAS_MAX if maximums is not None else 0
    if compress:
        raw = zlib.compress(raw, 6)
        flags |= COMPRESSED
    return bytes([flags]) + raw


def decode(blob: bytes) -> Tuple[array, Optional[array]]:
    flags, raw = blob[0], blob[1:]
    if flags & COMPRESSED:
        raw = zlib.decompress(raw)
    values = array("f")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    if not flags & HAS_MAX:
        return values, None
    half = len(values) // 2
    return values[:half], values[half:]


def rollup(rows: List[Tuple[array, Optional[array]]]) -> Tuple[array, array]:
    """Average and maximum per value of some rows (NaN ignored; rows of different length padded with NaN)."""
    size = max(len(v) for v, _ in rows)
    avg, top = array("f", [math.nan]) * size, array("f", [math.nan]) * size
    for i in range(size):
        total, count, best = 0.0, 0, -math.inf
        for values, maximums in rows:
            if i < len(values) and not math.isnan(values[i]):
                total += values[i]
                count += 1
                m = maximums[i] if maximums is not None and i < len(maximums) else values[i]
                if not math.isnan(m) and m > best:
                    best = m
        if count:
            avg[i] = total / count
            top[i] = best
    return avg, top


def choose_resolution(start: float, end: float, now: float, settings: Dict[str, int]) -> int:
    """Resolution of a time window: each sample up to 4 hours (while kept), 1-minute points up to 36 hours,
    5-minute points beyond (or when the finer rows of the window's start are no longer kept)."""
    span, age = end - start, now - start
    full = settings["full_hours"] * 3600
    if span <= 4 * 3600 and age <= full:
        return 0
    if span <= 36 * 3600 and age <= full + settings["minute_hours"] * 3600:
        return 60
    return 300


def retention(settings: Dict[str, int]) -> Dict[int, int]:
    """Seconds each resolution is kept."""
    full = settings["full_hours"] * 3600
    minute = full + settings["minute_hours"] * 3600
    return {0: full, 60: minute, 300: minute + settings["five_hours"] * 3600}


class HistoryStore:
    """`settings(cluster)`: the cluster's history settings (compress, full_hours, minute_hours, five_hours)."""

    def __init__(self, settings: Callable[[str], Dict[str, Any]], path: str = HISTORY_DB_PATH):
        self.path = path
        self._settings = settings
        db_dir = os.path.dirname(path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        with self._connect() as conn:
            # auto_vacuum must be set before the first table: freed pages go back to the file system (cleanup)
            conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
        # writer thread state: series ids, metric key positions per (cluster, kind)
        self._series: Dict[Tuple[str, str, str], int] = {}
        self._keys: Dict[Tuple[str, str], Dict[str, int]] = {}
        self._queue: "queue.Queue[Optional[Callable[[sqlite3.Connection], None]]]" = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="history-writer", daemon=True)
        self._thread.start()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute("PRAGMA synchronous = NORMAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # --- writer thread ---

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            try:
                with self._connect() as conn:
                    job(conn)
            except Exception as e:
                logger.error(f"History store: {e}")

    def close(self) -> None:
        self._queue.put(None)
        self._thread.join(timeout=30)

    def flush(self, timeout: float = 30) -> None:
        """Wait until the queued jobs are done (tests)."""
        done = threading.Event()
        self._queue.put(lambda _conn: done.set())
        done.wait(timeout)

    def _series_id(self, conn: sqlite3.Connection, cluster: str, kind: str, entity: str, name: str) -> int:
        key = (cluster, kind, entity)
        if key not in self._series:
            conn.execute("INSERT OR IGNORE INTO series (cluster, kind, entity, name) VALUES (?, ?, ?, ?)",
                         (cluster, kind, entity, name))
            self._series[key] = conn.execute(
                "SELECT id FROM series WHERE cluster = ? AND kind = ? AND entity = ?", key).fetchone()[0]
            conn.execute("UPDATE series SET name = ? WHERE id = ?", (name, self._series[key]))
        return self._series[key]

    def _key_index(self, conn: sqlite3.Connection, cluster: str, kind: str) -> Dict[str, int]:
        if (cluster, kind) not in self._keys:
            rows = conn.execute("SELECT idx, key FROM metric_keys WHERE cluster = ? AND kind = ?", (cluster, kind))
            self._keys[(cluster, kind)] = {key: idx for idx, key in rows}
        return self._keys[(cluster, kind)]

    def add(self, cluster: str, kind: str, at: float, entries: Dict[str, Dict[str, Any]]) -> None:
        """Store one sample: entity id -> {"name", "metrics": key -> value} (the shape of PerfHistory.add)."""
        ts = int(round(at))
        rows = [(entity, e.get("name") or entity, dict(e["metrics"])) for entity, e in entries.items()]
        self._queue.put(lambda conn: self._write(conn, cluster, kind, ts, rows))

    def _write(self, conn: sqlite3.Connection, cluster: str, kind: str, ts: int,
               rows: List[Tuple[str, str, Dict[str, Any]]]) -> None:
        index = self._key_index(conn, cluster, kind)
        compress = bool(self._settings(cluster)["compress"])
        inserts, usage = [], []
        for entity, name, metrics in rows:
            for key in metrics:
                if key not in index:
                    index[key] = len(index)
                    conn.execute("INSERT INTO metric_keys (cluster, kind, idx, key) VALUES (?, ?, ?, ?)",
                                 (cluster, kind, index[key], key))
            values = array("f", [math.nan]) * len(index)
            for key, v in metrics.items():
                if v is not None:
                    values[index[key]] = v
            blob = encode(values, None, compress)
            series = self._series_id(conn, cluster, kind, entity, name)
            inserts.append((series, 0, ts, blob))
            usage.append((series, 0, len(blob)))
        self._insert(conn, inserts, usage)

    @staticmethod
    def _insert(conn: sqlite3.Connection, inserts: List[Tuple[int, int, int, bytes]],
                usage: List[Tuple[int, int, int]]) -> None:
        conn.executemany("INSERT OR REPLACE INTO samples (series, resolution, ts, data) VALUES (?, ?, ?, ?)", inserts)
        conn.executemany(
            "INSERT INTO usage (series, resolution, rows, bytes) VALUES (?, ?, 1, ?) "
            "ON CONFLICT (series, resolution) DO UPDATE SET rows = rows + 1, bytes = bytes + excluded.bytes", usage)

    def maintain(self, now: Optional[float] = None) -> None:
        """Queue the rollups and the cleanup of every cluster (once a minute)."""
        self._queue.put(lambda conn: self._maintain(conn, now or time.time()))

    def _maintain(self, conn: sqlite3.Connection, now: float) -> None:
        groups = conn.execute("SELECT DISTINCT cluster, kind FROM series").fetchall()
        for cluster, kind in groups:
            settings = self._settings(cluster)
            ids = [r[0] for r in conn.execute("SELECT id FROM series WHERE cluster = ? AND kind = ?", (cluster, kind))]
            self._rollup(conn, cluster, kind, ids, 0, 60, int(now - ROLLUP_DELAY) // 60 * 60, settings)
            done60 = self._done(conn, cluster, kind, 60) or 0
            self._rollup(conn, cluster, kind, ids, 60, 300, done60 // 300 * 300, settings)
            for resolution, seconds in retention(settings).items():
                self._prune(conn, ids, resolution, int(now - seconds))
        conn.execute("PRAGMA incremental_vacuum")

    @staticmethod
    def _done(conn: sqlite3.Connection, cluster: str, kind: str, resolution: int) -> Optional[int]:
        row = conn.execute("SELECT done FROM rollups WHERE cluster = ? AND kind = ? AND resolution = ?",
                           (cluster, kind, resolution)).fetchone()
        return row[0] if row else None

    def _rollup(self, conn: sqlite3.Connection, cluster: str, kind: str, ids: List[int], source: int, target: int,
                until: int, settings: Dict[str, Any]) -> None:
        """Roll the `source` rows of [done, until) up into `target` points (bucket start = point time)."""
        done = self._done(conn, cluster, kind, target)
        if done is None:
            first = conn.execute(
                f"SELECT MIN(ts) FROM samples WHERE resolution = ? AND series IN ({','.join('?' * len(ids))})",
                (source, *ids)).fetchone()[0]
            if first is None:
                return
            done = first // target * target
        if until <= done:
            return
        compress = bool(settings["compress"])
        inserts, usage = [], []
        for series in ids:
            buckets: Dict[int, List[Tuple[array, Optional[array]]]] = {}
            for ts, blob in conn.execute(
                    "SELECT ts, data FROM samples WHERE series = ? AND resolution = ? AND ts >= ? AND ts < ? ORDER BY ts",
                    (series, source, done, until)):
                buckets.setdefault(ts // target * target, []).append(decode(blob))
            for bucket, rows in buckets.items():
                avg, top = rollup(rows)
                blob = encode(avg, top, compress)
                inserts.append((series, target, bucket, blob))
                usage.append((series, target, len(blob)))
        self._insert(conn, inserts, usage)
        conn.execute("INSERT OR REPLACE INTO rollups (cluster, kind, resolution, done) VALUES (?, ?, ?, ?)",
                     (cluster, kind, target, until))

    @staticmethod
    def _prune(conn: sqlite3.Connection, ids: List[int], resolution: int, cutoff: int) -> None:
        for series in ids:
            count, size = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM samples WHERE series = ? AND resolution = ? AND ts < ?",
                (series, resolution, cutoff)).fetchone()
            if not count:
                continue
            conn.execute("DELETE FROM samples WHERE series = ? AND resolution = ? AND ts < ?", (series, resolution, cutoff))
            conn.execute("UPDATE usage SET rows = rows - ?, bytes = bytes - ? WHERE series = ? AND resolution = ?",
                         (count, size, series, resolution))

    def delete_cluster(self, cluster: str) -> None:
        """Queue the removal of a cluster's whole history (cluster removed)."""
        self._queue.put(lambda conn: self._delete_cluster(conn, cluster))

    def _delete_cluster(self, conn: sqlite3.Connection, cluster: str) -> None:
        ids = [r[0] for r in conn.execute("SELECT id FROM series WHERE cluster = ?", (cluster,))]
        for series in ids:
            conn.execute("DELETE FROM samples WHERE series = ?", (series,))
            conn.execute("DELETE FROM usage WHERE series = ?", (series,))
        conn.execute("DELETE FROM series WHERE cluster = ?", (cluster,))
        conn.execute("DELETE FROM metric_keys WHERE cluster = ?", (cluster,))
        conn.execute("DELETE FROM rollups WHERE cluster = ?", (cluster,))
        conn.execute("PRAGMA incremental_vacuum")
        self._series = {k: v for k, v in self._series.items() if k[0] != cluster}
        self._keys = {k: v for k, v in self._keys.items() if k[0] != cluster}

    # --- reads (any thread) ---

    def series(self, cluster: str, kind: str, metrics: List[str], resolution: int, start: float, end: float,
               node: Optional[str] = None, only: Optional[set] = None, after: bool = False) -> Dict[str, Any]:
        """Points of `resolution` in [start, end] (`after`: start excluded) in the shape of PerfHistory.series, plus
        `maximums` (1-minute / 5-minute points) and `resolution`."""
        with self._connect() as conn:
            index = {key: idx for idx, key in conn.execute(
                "SELECT idx, key FROM metric_keys WHERE cluster = ? AND kind = ?", (cluster, kind))}
            every = conn.execute("SELECT id, entity, name FROM series WHERE cluster = ? AND kind = ?", (cluster, kind)).fetchall()
            entities = [(sid, entity, name) for sid, entity, name in every
                        if (not node or entity == node) and (only is None or entity in only)]
            op = ">" if after else ">="
            points: Dict[str, Dict[int, Tuple[array, Optional[array]]]] = {}
            for sid, entity, _ in entities:
                points[entity] = {ts: decode(blob) for ts, blob in conn.execute(
                    f"SELECT ts, data FROM samples WHERE series = ? AND resolution = ? AND ts {op} ? AND ts <= ?",
                    (sid, resolution, start, end))}
            # the points of the kind, also when the filtered nodes / pipelines have none (like the memory history)
            timestamps = sorted({ts for per in points.values() for ts in per} | {r[0] for r in conn.execute(
                f"SELECT DISTINCT ts FROM samples WHERE resolution = ? AND ts {op} ? AND ts <= ? "
                f"AND series IN ({','.join('?' * len(every))})", (resolution, start, end, *(r[0] for r in every)))})
        names = {entity: name or entity for _, entity, name in entities}

        def column(entity: str, idx: Optional[int], use_max: bool) -> List[Optional[float]]:
            out = []
            for ts in timestamps:
                row = points[entity].get(ts)
                arr = (row[1] if use_max else row[0]) if row else None
                v = arr[idx] if arr is not None and idx is not None and idx < len(arr) else math.nan
                out.append(None if math.isnan(v) else round(v, 3))
            return out

        result: Dict[str, Dict[str, List[Optional[float]]]] = {}
        maximums: Dict[str, Dict[str, List[Optional[float]]]] = {}
        shown = sorted((e for e in points if points[e]), key=lambda e: names.get(e, e))
        for key in metrics:
            idx = index.get(key)
            result[key], maximums[key] = {}, {}
            for entity in shown:
                values = column(entity, idx, False)
                if any(v is not None for v in values):
                    result[key][entity] = values
                    if resolution:
                        maximums[key][entity] = column(entity, idx, True)
        return {
            "timestamps": timestamps,
            "nodes": {e: names[e] for e in shown},
            "series": result,
            "maximums": maximums if resolution else None,
            "resolution": resolution,
        }

    def recent(self, cluster: str, kind: str, since: float) -> List[Tuple[float, Dict[str, Dict[str, Any]]]]:
        """Full detail samples after `since` in the shape of PerfHistory.add (memory history after a restart)."""
        with self._connect() as conn:
            keys = {idx: key for idx, key in conn.execute(
                "SELECT idx, key FROM metric_keys WHERE cluster = ? AND kind = ?", (cluster, kind))}
            samples: Dict[int, Dict[str, Dict[str, Any]]] = {}
            for entity, name, ts, blob in conn.execute(
                    "SELECT s.entity, s.name, p.ts, p.data FROM series s JOIN samples p ON p.series = s.id "
                    "WHERE s.cluster = ? AND s.kind = ? AND p.resolution = 0 AND p.ts > ?", (cluster, kind, since)):
                values, _ = decode(blob)
                metrics = {keys[i]: (None if math.isnan(v) else v) for i, v in enumerate(values) if i in keys}
                samples.setdefault(ts, {})[entity] = {"name": name or entity, "metrics": metrics}
        return sorted(samples.items())

    def usage(self) -> Dict[str, Any]:
        """Rows and bytes per cluster and resolution, and the size of the file."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT s.cluster, u.resolution, SUM(u.rows), SUM(u.bytes) FROM usage u JOIN series s ON s.id = u.series "
                "GROUP BY s.cluster, u.resolution").fetchall()
            page_size = conn.execute("PRAGMA page_size").fetchone()[0]
            pages = conn.execute("PRAGMA page_count").fetchone()[0]
        clusters: Dict[str, Dict[str, Any]] = {}
        for cluster, resolution, count, size in rows:
            clusters.setdefault(cluster, {})[str(resolution)] = {"rows": count, "bytes": size}
        wal = self.path + "-wal"
        return {"clusters": clusters, "file_bytes": page_size * pages + (os.path.getsize(wal) if os.path.exists(wal) else 0)}
