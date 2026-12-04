# Performance metrics per node from _nodes/stats (ES 9), for the performance page / node drawer:
# rates and latencies from counter deltas, current values, and a compact in-memory history (default 2 hours).
#
# Metric keys are flat strings: "index_rate", "query_latency_ms", "tp.write.queue", "br.parent.percent", ...
# Thread pools and breakers are discovered from the response (names differ per version / plugins).

import math
import time
from array import array
from typing import Any, Dict, List, Optional, Tuple

PERF_STATS_METRICS = "indices,thread_pool,jvm,breaker,fs,transport,http"
PERF_STATS_INDEX_METRICS = "indexing,search,bulk,merge,refresh,flush,query_cache,request_cache,fielddata"
PERF_STATS_FILTER = [
    "nodes.*.name", "nodes.*.timestamp",
    "nodes.*.indices.indexing.index_total", "nodes.*.indices.indexing.index_time_in_millis",
    "nodes.*.indices.bulk.total_operations", "nodes.*.indices.bulk.total_time_in_millis",
    "nodes.*.indices.search.query_total", "nodes.*.indices.search.query_time_in_millis",
    "nodes.*.indices.search.fetch_total", "nodes.*.indices.search.fetch_time_in_millis",
    "nodes.*.indices.search.scroll_current", "nodes.*.indices.search.open_contexts",
    "nodes.*.indices.refresh.total_time_in_millis",
    "nodes.*.indices.flush.total", "nodes.*.indices.flush.total_time_in_millis",
    "nodes.*.indices.merges.current", "nodes.*.indices.merges.total_time_in_millis",
    "nodes.*.indices.merges.total_throttled_time_in_millis",
    "nodes.*.indices.query_cache.hit_count", "nodes.*.indices.query_cache.miss_count",
    "nodes.*.indices.query_cache.evictions",
    "nodes.*.indices.request_cache.hit_count", "nodes.*.indices.request_cache.miss_count",
    "nodes.*.indices.request_cache.evictions",
    "nodes.*.indices.fielddata.memory_size_in_bytes", "nodes.*.indices.fielddata.evictions",
    "nodes.*.thread_pool.*.active", "nodes.*.thread_pool.*.queue", "nodes.*.thread_pool.*.rejected",
    "nodes.*.jvm.mem.heap_used_in_bytes", "nodes.*.jvm.mem.heap_max_in_bytes",
    "nodes.*.jvm.gc.collectors.*.collection_count", "nodes.*.jvm.gc.collectors.*.collection_time_in_millis",
    "nodes.*.breakers.*.estimated_size_in_bytes", "nodes.*.breakers.*.limit_size_in_bytes",
    "nodes.*.breakers.*.tripped",
    "nodes.*.fs.io_stats.total.read_operations", "nodes.*.fs.io_stats.total.write_operations",
    "nodes.*.fs.io_stats.total.read_kilobytes", "nodes.*.fs.io_stats.total.write_kilobytes",
    "nodes.*.transport.rx_size_in_bytes", "nodes.*.transport.tx_size_in_bytes",
    "nodes.*.http.current_open",
]

# Primaries only (the node counters include the replicas): from _stats, summed over all indices
PRIMARY_STATS_FILTER = "_all.primaries.indexing.index_total"
# History entity of the cluster-level metrics (not a node)
CLUSTER_ENTITY = "_cluster"
CLUSTER_ENTITY_NAME = "Cluster (primaries)"

HISTORY_SECONDS = 2 * 3600
MB = 1024 * 1024


def _get(d: Dict[str, Any], path: str) -> Any:
    for part in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(part)
    return d


def raw_counters(n: Dict[str, Any]) -> Dict[str, Any]:
    """Monotonic counters of one node (the rates are computed from two of these)."""
    c = {
        "timestamp": n.get("timestamp"),
        "index_total": _get(n, "indices.indexing.index_total"),
        "index_ms": _get(n, "indices.indexing.index_time_in_millis"),
        "bulk_total": _get(n, "indices.bulk.total_operations"),
        "bulk_ms": _get(n, "indices.bulk.total_time_in_millis"),
        "query_total": _get(n, "indices.search.query_total"),
        "query_ms": _get(n, "indices.search.query_time_in_millis"),
        "fetch_total": _get(n, "indices.search.fetch_total"),
        "fetch_ms": _get(n, "indices.search.fetch_time_in_millis"),
        "refresh_ms": _get(n, "indices.refresh.total_time_in_millis"),
        "flush_total": _get(n, "indices.flush.total"),
        "flush_ms": _get(n, "indices.flush.total_time_in_millis"),
        "merge_ms": _get(n, "indices.merges.total_time_in_millis"),
        "merge_throttled_ms": _get(n, "indices.merges.total_throttled_time_in_millis"),
        "qc_hit": _get(n, "indices.query_cache.hit_count"),
        "qc_miss": _get(n, "indices.query_cache.miss_count"),
        "qc_evictions": _get(n, "indices.query_cache.evictions"),
        "rc_hit": _get(n, "indices.request_cache.hit_count"),
        "rc_miss": _get(n, "indices.request_cache.miss_count"),
        "rc_evictions": _get(n, "indices.request_cache.evictions"),
        "fd_evictions": _get(n, "indices.fielddata.evictions"),
        "gc_young_count": _get(n, "jvm.gc.collectors.young.collection_count"),
        "gc_young_ms": _get(n, "jvm.gc.collectors.young.collection_time_in_millis"),
        "gc_old_count": _get(n, "jvm.gc.collectors.old.collection_count"),
        "gc_old_ms": _get(n, "jvm.gc.collectors.old.collection_time_in_millis"),
        "disk_read_ops": _get(n, "fs.io_stats.total.read_operations"),
        "disk_write_ops": _get(n, "fs.io_stats.total.write_operations"),
        "disk_read_kb": _get(n, "fs.io_stats.total.read_kilobytes"),
        "disk_write_kb": _get(n, "fs.io_stats.total.write_kilobytes"),
        "transport_rx": _get(n, "transport.rx_size_in_bytes"),
        "transport_tx": _get(n, "transport.tx_size_in_bytes"),
    }
    for pool, p in (n.get("thread_pool") or {}).items():
        c[f"tp.{pool}.rejected"] = p.get("rejected")
    for name, b in (n.get("breakers") or {}).items():
        c[f"br.{name}.tripped"] = b.get("tripped")
    return c


def _delta(cur: Dict[str, Any], prev: Dict[str, Any], key: str) -> Optional[float]:
    v1, v0 = cur.get(key), prev.get(key)
    if v1 is None or v0 is None or v1 < v0:
        return None
    return v1 - v0


def derive(n: Dict[str, Any], cur: Dict[str, Any], prev: Optional[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """Metrics of one node: current values always, rates / latencies / hit ratios when a previous sample exists."""
    m: Dict[str, Optional[float]] = {
        "scroll_current": _get(n, "indices.search.scroll_current"),
        "open_contexts": _get(n, "indices.search.open_contexts"),
        "merges_current": _get(n, "indices.merges.current"),
        "fielddata_bytes": _get(n, "indices.fielddata.memory_size_in_bytes"),
        "heap_used": _get(n, "jvm.mem.heap_used_in_bytes"),
        "http_open": _get(n, "http.current_open"),
    }
    heap_max = _get(n, "jvm.mem.heap_max_in_bytes")
    m["heap_percent"] = round(m["heap_used"] / heap_max * 100, 1) if m["heap_used"] is not None and heap_max else None
    for pool, p in (n.get("thread_pool") or {}).items():
        m[f"tp.{pool}.active"] = p.get("active")
        m[f"tp.{pool}.queue"] = p.get("queue")
    for name, b in (n.get("breakers") or {}).items():
        est, limit = b.get("estimated_size_in_bytes"), b.get("limit_size_in_bytes")
        m[f"br.{name}.percent"] = round(est / limit * 100, 1) if est is not None and limit and limit > 0 else None

    t1, t0 = cur.get("timestamp"), (prev or {}).get("timestamp")
    seconds = (t1 - t0) / 1000 if prev and t1 is not None and t0 is not None and t1 > t0 else None

    def rate(key: str, scale: float = 1.0) -> Optional[float]:
        if seconds is None:
            return None
        d = _delta(cur, prev, key)
        return None if d is None else round(d * scale / seconds, 3)

    def latency(ms_key: str, total_key: str) -> Optional[float]:
        """Average ms per operation in the interval (0 operations -> None)."""
        if seconds is None:
            return None
        d_ms, d_n = _delta(cur, prev, ms_key), _delta(cur, prev, total_key)
        return round(d_ms / d_n, 2) if d_ms is not None and d_n else None

    def hit_ratio(hit: str, miss: str) -> Optional[float]:
        if seconds is None:
            return None
        h, x = _delta(cur, prev, hit), _delta(cur, prev, miss)
        return round(h / (h + x) * 100, 1) if h is not None and x is not None and h + x else None

    m.update({
        "index_rate": rate("index_total"),
        "index_latency_ms": latency("index_ms", "index_total"),
        "bulk_rate": rate("bulk_total"),
        "bulk_latency_ms": latency("bulk_ms", "bulk_total"),
        "refresh_ms_per_s": rate("refresh_ms"),
        "flush_rate": rate("flush_total"),
        "flush_ms_per_s": rate("flush_ms"),
        "query_rate": rate("query_total"),
        "query_latency_ms": latency("query_ms", "query_total"),
        "fetch_rate": rate("fetch_total"),
        "fetch_latency_ms": latency("fetch_ms", "fetch_total"),
        "merge_ms_per_s": rate("merge_ms"),
        "merge_throttled_ms_per_s": rate("merge_throttled_ms"),
        "query_cache_hit_ratio": hit_ratio("qc_hit", "qc_miss"),
        "query_cache_evictions_rate": rate("qc_evictions"),
        "request_cache_hit_ratio": hit_ratio("rc_hit", "rc_miss"),
        "request_cache_evictions_rate": rate("rc_evictions"),
        "fielddata_evictions_rate": rate("fd_evictions"),
        "gc_young_rate": rate("gc_young_count"),
        "gc_young_ms_per_s": rate("gc_young_ms"),
        "gc_old_rate": rate("gc_old_count"),
        "gc_old_ms_per_s": rate("gc_old_ms"),
        "disk_read_ops_rate": rate("disk_read_ops"),
        "disk_write_ops_rate": rate("disk_write_ops"),
        "disk_read_mb_s": rate("disk_read_kb", 1024 / MB),
        "disk_write_mb_s": rate("disk_write_kb", 1024 / MB),
        "transport_rx_mb_s": rate("transport_rx", 1 / MB),
        "transport_tx_mb_s": rate("transport_tx", 1 / MB),
    })
    for key in cur:
        if key.startswith("tp.") and key.endswith(".rejected"):
            m[key[:-len("rejected")] + "rejected_rate"] = rate(key)
        elif key.startswith("br.") and key.endswith(".tripped"):
            m[key[:-len("tripped")] + "tripped_rate"] = rate(key)
    return m


def summarize_perf(stats: Dict[str, Any], prev_counters: Optional[Dict[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """Metrics per node (+ counters for the next sample)."""
    prev_counters = prev_counters or {}
    nodes, counters = {}, {}
    for node_id, n in (stats.get("nodes") or {}).items():
        counters[node_id] = raw_counters(n)
        nodes[node_id] = {"name": n.get("name"), "metrics": derive(n, counters[node_id], prev_counters.get(node_id))}
    return {"nodes": nodes, "counters": counters}


def primary_counters(stats: Dict[str, Any], at: float) -> Dict[str, Any]:
    """Primaries indexing counter from _stats (`at`: epoch seconds of the request, _stats has no timestamp)."""
    return {"timestamp": at * 1000, "index_total": _get(stats, "_all.primaries.indexing.index_total")}


def primary_metrics(cur: Dict[str, Any], prev: Optional[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """Cluster-level primaries indexing rate (None without a previous sample)."""
    t1, t0 = cur.get("timestamp"), (prev or {}).get("timestamp")
    if not prev or t1 is None or t0 is None or t1 <= t0:
        return {"primary_index_rate": None}
    d = _delta(cur, prev, "index_total")
    return {"primary_index_rate": None if d is None else round(d / ((t1 - t0) / 1000), 3)}


class PerfHistory:
    """Samples of the last HISTORY_SECONDS, compact: per sample one float32 array per node, values in the order of
    `keys` (grows when new metrics appear; NaN = no value). Filled with each sample (background polling).
    With a `store` (history_store.HistoryStore) each sample is also written to disk as `cluster` / `kind`."""

    def __init__(self, max_age: float = HISTORY_SECONDS, store: Any = None, cluster: str = "", kind: str = ""):
        self.max_age = max_age
        self.store, self.cluster, self.kind = store, cluster, kind
        self.keys: List[str] = []
        self._index: Dict[str, int] = {}
        self.names: Dict[str, str] = {}
        self._samples: List[Tuple[float, Dict[str, array]]] = []  # (epoch seconds, node id -> values)

    def add(self, at: float, nodes: Dict[str, Dict[str, Any]]) -> None:
        self._append(at, nodes)
        if self.store:
            self.store.add(self.cluster, self.kind, at, nodes)

    def preload(self, samples: List[Tuple[float, Dict[str, Dict[str, Any]]]]) -> None:
        """Samples read back from the store (after a restart), older than the ones collected since."""
        current = self._samples
        self._samples = []
        first = current[0][0] if current else math.inf
        for at, nodes in samples:
            if at < first:
                self._append(at, nodes)
        self._samples.extend(current)
        self.prune()

    def oldest(self) -> Optional[float]:
        return self._samples[0][0] if self._samples else None

    def _append(self, at: float, nodes: Dict[str, Dict[str, Any]]) -> None:
        values = {}
        for node_id, node in nodes.items():
            self.names[node_id] = node.get("name") or node_id
            metrics = node["metrics"]
            for key in metrics:
                if key not in self._index:
                    self._index[key] = len(self.keys)
                    self.keys.append(key)
            row = array("f", [math.nan]) * len(self.keys)
            for key, v in metrics.items():
                if v is not None:
                    row[self._index[key]] = v
            values[node_id] = row
        self._samples.append((at, values))
        self.prune(at)

    def prune(self, now: Optional[float] = None) -> None:
        cutoff = (now or time.time()) - self.max_age
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.pop(0)

    def series(self, metrics: List[str], since: float = 0, node: Optional[str] = None,
               only: Optional[set] = None, until: Optional[float] = None) -> Dict[str, Any]:
        """Timestamps after `since` (up to `until`) and per metric, per node (or only `node`, an id, or the ids in
        `only`) the values (None for missing)."""
        self.prune()
        samples = [s for s in self._samples if s[0] > since and (until is None or s[0] <= until)]
        node_ids = sorted({node_id for _, values in samples for node_id in values
                           if (not node or node_id == node) and (only is None or node_id in only)},
                          key=lambda i: self.names.get(i, i))
        result: Dict[str, Dict[str, List[Optional[float]]]] = {}
        for key in metrics:
            idx = self._index.get(key)
            per_node: Dict[str, List[Optional[float]]] = {}
            for node_id in node_ids:
                points = []
                for _, values in samples:
                    row = values.get(node_id)
                    v = row[idx] if row is not None and idx is not None and idx < len(row) else math.nan
                    points.append(None if math.isnan(v) else round(v, 3))
                if any(p is not None for p in points):
                    per_node[node_id] = points
            result[key] = per_node
        return {
            "timestamps": [at for at, _ in samples],
            "nodes": {node_id: self.names.get(node_id, node_id) for node_id in node_ids},
            "series": result,
            "maximums": None,
            "resolution": 0,
        }

    def __len__(self) -> int:
        return len(self._samples)
