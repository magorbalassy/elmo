# Ingest pipeline stats from _nodes/stats/ingest (ES 9), summed over all nodes, for the ingest page:
# per pipeline docs/s, average ms per doc, failures/s, docs in flight and bytes in / out (rates from counter deltas
# per node), the per-node values of each pipeline (busiest nodes), and on demand the processors of one pipeline.
#
# Pipeline counts include pipelines called from other pipelines (pipeline processor), so the sum over the pipelines
# can be more than the docs ingested (`total`, counted once per document on the node that ran its first pipeline).

from typing import Any, Dict, List, Optional

INGEST_STATS_METRICS = "ingest"
_PIPELINE_FIELDS = ("count", "time_in_millis", "current", "failed",
                    "ingested_as_first_pipeline_in_bytes", "produced_as_first_pipeline_in_bytes")
INGEST_STATS_FILTER = [
    "nodes.*.name", "nodes.*.timestamp", "nodes.*.ingest.total",
    *(f"nodes.*.ingest.pipelines.*.{f}" for f in _PIPELINE_FIELDS),
]
# Busiest nodes listed per pipeline (on click)
MAX_PIPELINE_NODES = 50
# Metrics kept in the history per pipeline
HISTORY_METRICS = ("docs_rate", "latency_ms", "failed_rate")

# counter name -> field in the ES response
_COUNTERS = {"count": "count", "time_ms": "time_in_millis", "failed": "failed",
             "bytes_in": "ingested_as_first_pipeline_in_bytes", "bytes_out": "produced_as_first_pipeline_in_bytes"}


def pipeline_filter(name: str) -> List[str]:
    """filter_path of one pipeline's processors (dots in the name escaped, commas would split the list)."""
    escaped = name.replace("\\", "\\\\").replace(".", "\\.").replace(",", "*")
    return ["nodes.*.name", f"nodes.*.ingest.pipelines.{escaped}.processors"]


def _counters(stats: Dict[str, Any]) -> Dict[str, Optional[int]]:
    return {key: stats.get(field) for key, field in _COUNTERS.items()}


def _delta(cur: Dict[str, Any], prev: Optional[Dict[str, Any]], key: str) -> Optional[float]:
    if not prev:
        return None
    v1, v0 = cur.get(key), prev.get(key)
    if v1 is None or v0 is None or v1 < v0:
        return None
    return v1 - v0


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return None if value is None else round(value, digits)


class _Sum:
    """Lifetime totals, docs in flight and interval deltas of one pipeline (or all docs) over the nodes."""

    def __init__(self):
        self.totals = {key: 0 for key in _COUNTERS}
        self.current = 0
        self.rates: Dict[str, Optional[float]] = {key: None for key in _COUNTERS}
        self.d_time = 0.0
        self.d_count = 0.0
        self.nodes = 0

    def add(self, cur: Dict[str, Any], current: Optional[int], prev: Optional[Dict[str, Any]],
            seconds: Optional[float]) -> Dict[str, Optional[float]]:
        """Add one node; returns that node's rates and latency."""
        for key in _COUNTERS:
            self.totals[key] += cur.get(key) or 0
        self.current += current or 0
        if cur.get("count"):
            self.nodes += 1
        node: Dict[str, Optional[float]] = {key: None for key in _COUNTERS}
        if seconds:
            for key in _COUNTERS:
                d = _delta(cur, prev, key)
                if d is not None:
                    node[key] = d / seconds
                    self.rates[key] = (self.rates[key] or 0) + node[key]
            d_time, d_count = _delta(cur, prev, "time_ms"), _delta(cur, prev, "count")
            if d_time is not None and d_count is not None:
                self.d_time += d_time
                self.d_count += d_count
                node["latency"] = d_time / d_count if d_count else None
        return node

    def result(self) -> Dict[str, Any]:
        t = self.totals
        return {
            "count": t["count"], "failed": t["failed"], "time_ms": t["time_ms"], "current": self.current,
            "bytes_in": t["bytes_in"], "bytes_out": t["bytes_out"], "nodes": self.nodes,
            "docs_rate": _round(self.rates["count"]),
            "latency_ms": _round(self.d_time / self.d_count, 2) if self.d_count else None,
            "failed_rate": _round(self.rates["failed"]),
            "bytes_in_rate": _round(self.rates["bytes_in"]),
            "bytes_out_rate": _round(self.rates["bytes_out"]),
            "lifetime_latency_ms": round(t["time_ms"] / t["count"], 2) if t["count"] else None,
        }


def summarize_ingest(stats: Dict[str, Any], prev_counters: Optional[Dict[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """Pipelines summed over the nodes (busiest first), all docs ingested (`total`), the per-node values of each
    pipeline (`by_pipeline`, not served as it is) and the counters for the next sample."""
    prev_counters = prev_counters or {}
    total = _Sum()
    sums: Dict[str, _Sum] = {}
    by_pipeline: Dict[str, List[Dict[str, Any]]] = {}
    counters: Dict[str, Dict[str, Any]] = {}
    for node_id, n in (stats.get("nodes") or {}).items():
        ingest = n.get("ingest") or {}
        prev = prev_counters.get(node_id)
        t1, t0 = n.get("timestamp"), (prev or {}).get("timestamp")
        seconds = (t1 - t0) / 1000 if prev and t1 is not None and t0 is not None and t1 > t0 else None
        cur = {"timestamp": t1, "total": _counters(ingest.get("total") or {}), "pipelines": {}}
        total.add(cur["total"], (ingest.get("total") or {}).get("current"), (prev or {}).get("total"), seconds)
        for name, p in (ingest.get("pipelines") or {}).items():
            c = cur["pipelines"][name] = _counters(p)
            node = sums.setdefault(name, _Sum()).add(c, p.get("current"), ((prev or {}).get("pipelines") or {}).get(name),
                                                     seconds)
            if c.get("count") or p.get("current"):
                by_pipeline.setdefault(name, []).append({
                    "id": node_id, "name": n.get("name") or node_id, "count": c.get("count"), "failed": c.get("failed"),
                    "current": p.get("current"), "docs_rate": _round(node["count"]),
                    "latency_ms": _round(node.get("latency"), 2), "failed_rate": _round(node["failed"]),
                })
        counters[node_id] = cur
    pipelines = [{"name": name, **s.result()} for name, s in sums.items()]
    pipelines.sort(key=lambda p: (-(p["docs_rate"] or 0), -p["count"], p["name"]))
    return {
        "pipelines": pipelines,
        "total": total.result(),
        "node_count": len(counters),
        "by_pipeline": by_pipeline,
        "counters": counters,
    }


def history_entries(pipelines: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Pipelines in the shape of PerfHistory.add (one "node" per pipeline)."""
    return {p["name"]: {"name": p["name"], "metrics": {k: p[k] for k in HISTORY_METRICS}} for p in pipelines}


def pipeline_nodes(summary: Dict[str, Any], name: str) -> Dict[str, Any]:
    """Nodes that ran the pipeline (or have docs in it now), busiest first (at most MAX_PIPELINE_NODES)."""
    nodes = sorted(summary["by_pipeline"].get(name, []),
                   key=lambda n: (-(n["docs_rate"] or 0), -(n["count"] or 0), n["name"]))
    return {"nodes_total": len(nodes), "nodes": nodes[:MAX_PIPELINE_NODES]}


def summarize_processors(stats: Dict[str, Any], name: str) -> List[Dict[str, Any]]:
    """Processors of one pipeline in their order, summed over the nodes (counts since each node started):
    docs, failures, time, average ms per doc and share of the pipeline's processor time."""
    rows: List[Dict[str, Any]] = []
    for n in (stats.get("nodes") or {}).values():
        processors = (((n.get("ingest") or {}).get("pipelines") or {}).get(name) or {}).get("processors") or []
        for i, entry in enumerate(processors):
            if not isinstance(entry, dict) or not entry:
                continue
            key, value = next(iter(entry.items()))
            s = (value or {}).get("stats") or {}
            if i >= len(rows):
                rows.append({"position": i + 1, "name": key, "type": (value or {}).get("type") or key.split(":")[0],
                             "count": 0, "failed": 0, "current": 0, "time_ms": 0})
            row = rows[i]
            for k, field in (("count", "count"), ("failed", "failed"), ("current", "current"), ("time_ms", "time_in_millis")):
                row[k] += s.get(field) or 0
    total_ms = sum(r["time_ms"] for r in rows)
    for r in rows:
        r["avg_ms"] = round(r["time_ms"] / r["count"], 3) if r["count"] else None
        r["time_percent"] = round(r["time_ms"] / total_ms * 100, 1) if total_ms else None
    return rows
