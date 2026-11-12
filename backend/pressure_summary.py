# Indexing pressure per node from _nodes/stats/indexing_pressure,jvm (ES 9), prepared for the UI.
#
# Indexing pressure = memory held by indexing requests that are in flight on a node. Limit: indexing_pressure.memory.limit
# (default 10% of the heap). Coordinating + primary work is rejected when it would exceed the limit, replica work at
# 1.5x the limit. Rejections are the symptom; the stage holding the memory shows where the bottleneck is.

from typing import Any, Dict, List, Optional

from node_summary import _ip, _pct, node_group, role_letters

PRESSURE_STATS_METRICS = "indexing_pressure,jvm"
PRESSURE_STATS_FILTER = [
    "nodes.*.name", "nodes.*.ip", "nodes.*.roles", "nodes.*.timestamp",
    "nodes.*.indexing_pressure.memory",
    "nodes.*.jvm.mem.heap_used_in_bytes", "nodes.*.jvm.mem.heap_max_in_bytes",
]
REPLICA_LIMIT_FACTOR = 1.5
STAGES = ("coordinating", "primary", "replica")
# Roles of nodes that receive new writes: hot / content tiers, or generic data nodes (no tiers).
# Warm / cold / frozen nodes hold older, usually read-only data.
INDEXING_ROLES = {"data", "data_content", "data_hot"}
# A node counts as indexing (shown with "only nodes that index") when it has one of these roles, or was active
# in this window: memory in use now, or bytes processed / rejections since the previous sample.
ACTIVE_WINDOW_MS = 5 * 60 * 1000
# Metrics kept in the history per node (tier lines are aggregated in the UI)
HISTORY_METRICS = ("percent", "rejections_rate", "coordinating", "primary", "replica")


def split(coordinating: Optional[int], primary: Optional[int], replica: Optional[int]) -> Dict[str, Any]:
    """Share (%) of each stage in the memory in use and the stage holding the most (`bottleneck`, None when idle)."""
    values = {"coordinating": coordinating or 0, "primary": primary or 0, "replica": replica or 0}
    total = sum(values.values())
    if not total:
        return {"shares": None, "bottleneck": None}
    return {"shares": {k: round(v / total * 100, 1) for k, v in values.items()},
            "bottleneck": max(values, key=lambda k: values[k])}


def _counters(n: Dict[str, Any]) -> Dict[str, Any]:
    total = n.get("indexing_pressure", {}).get("memory", {}).get("total", {})
    return {"timestamp": n.get("timestamp"), "all_bytes": total.get("all_in_bytes"),
            **{s: total.get(f"{s}_rejections") for s in STAGES}}


def _increased(cur: Dict[str, Any], prev: Optional[Dict[str, Any]], key: str) -> bool:
    v1, v0 = cur.get(key), (prev or {}).get(key)
    return v1 is not None and v0 is not None and v1 > v0


def _last_active(n: Dict[str, Any], cur: Dict[str, Any], prev: Optional[Dict[str, Any]]) -> Optional[int]:
    """ES timestamp (ms) of the last sample where the node did indexing work, carried over from the previous sample."""
    current = n.get("indexing_pressure", {}).get("memory", {}).get("current", {})
    active = (current.get("all_in_bytes") or 0) > 0 or any(_increased(cur, prev, k) for k in ("all_bytes", *STAGES))
    return cur.get("timestamp") if active else (prev or {}).get("last_active")


def _rate(cur: Dict[str, Any], prev: Optional[Dict[str, Any]], key: str) -> Optional[float]:
    if not prev:
        return None
    t1, t0, v1, v0 = cur.get("timestamp"), prev.get("timestamp"), cur.get(key), prev.get(key)
    if None in (t1, t0, v1, v0) or t1 <= t0 or v1 < v0:
        return None
    return round((v1 - v0) / ((t1 - t0) / 1000), 3)


def summarize_pressure(stats: Dict[str, Any], prev_counters: Optional[Dict[str, Dict[str, Any]]]) -> Dict[str, Any]:
    prev_counters = prev_counters or {}
    nodes, counters = [], {}
    for node_id, n in (stats.get("nodes") or {}).items():
        memory = n.get("indexing_pressure", {}).get("memory", {})
        current = memory.get("current", {})
        total = memory.get("total", {})
        limit = memory.get("limit_in_bytes")
        heap = n.get("jvm", {}).get("mem", {})
        roles = n.get("roles", [])
        counters[node_id] = _counters(n)
        prev = prev_counters.get(node_id)
        rates = {s: _rate(counters[node_id], prev, s) for s in STAGES}
        last_active = counters[node_id]["last_active"] = _last_active(n, counters[node_id], prev)
        ts = n.get("timestamp")
        known = [r for r in rates.values() if r is not None]
        nodes.append({
            "id": node_id,
            "name": n.get("name"),
            "ip": _ip(n.get("ip")),
            "roles": roles,
            "role_letters": role_letters(roles),
            "group": node_group(roles),
            "can_index": bool(INDEXING_ROLES & set(roles)),
            "last_active": last_active,
            "recently_active": last_active is not None and ts is not None and ts - last_active <= ACTIVE_WINDOW_MS,
            "limit": limit,
            "coordinating": current.get("coordinating_in_bytes"),
            "primary": current.get("primary_in_bytes"),
            "replica": current.get("replica_in_bytes"),
            "all": current.get("all_in_bytes"),
            # What is checked against the limits
            "percent": _pct(current.get("all_in_bytes"), limit),
            "coordinating_primary_percent": _pct(current.get("combined_coordinating_and_primary_in_bytes"), limit),
            "replica_percent": _pct(current.get("replica_in_bytes"), limit * REPLICA_LIMIT_FACTOR if limit else None),
            "rejections_rate": round(sum(known), 3) if known else None,
            **{f"{s}_rejections_rate": rates[s] for s in STAGES},
            "rejections_total": sum(total.get(f"{s}_rejections") or 0 for s in STAGES),
            "heap_percent": _pct(heap.get("heap_used_in_bytes"), heap.get("heap_max_in_bytes")),
            **split(current.get("coordinating_in_bytes"), current.get("primary_in_bytes"), current.get("replica_in_bytes")),
        })
    nodes.sort(key=lambda x: (x["name"] or "").lower())
    indexing = [n for n in nodes if n["can_index"] or n["recently_active"]]
    return {"nodes": nodes, "tiers": summarize_tiers(indexing), "tiers_all": summarize_tiers(nodes), "counters": counters}


def _max(nodes: List[Dict[str, Any]], key: str) -> Optional[Dict[str, Any]]:
    known = [n for n in nodes if n.get(key) is not None]
    return max(known, key=lambda n: n[key]) if known else None


def summarize_tiers(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Per tier (node group): node count, highest (with its node) and average use of the limit, memory per stage
    and its split, rejections/s (sum), highest heap. Tiers in the order hot, content, warm, cold, frozen, others."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for n in nodes:
        groups.setdefault(n["group"], []).append(n)
    order = ["hot", "content", "warm", "cold", "frozen", "coordinating", "master", "ml"]
    result = []
    for group in sorted(groups, key=lambda g: order.index(g) if g in order else len(order)):
        members = groups[group]
        top = _max(members, "percent")
        percents = [n["percent"] for n in members if n["percent"] is not None]
        rates = [n["rejections_rate"] for n in members if n["rejections_rate"] is not None]
        heap = _max(members, "heap_percent")
        memory = {stage: sum(n.get(stage) or 0 for n in members) for stage in STAGES}
        result.append({
            "group": group,
            "nodes": len(members),
            "max_percent": top["percent"] if top else None,
            "max_node": top["name"] if top else None,
            "avg_percent": round(sum(percents) / len(percents), 1) if percents else None,
            **memory,
            "all": sum(memory.values()),
            **split(*(memory[stage] for stage in STAGES)),
            "rejections_rate": round(sum(rates), 3) if rates else None,
            "rejecting": sum(1 for r in rates if r > 0),
            "max_heap_percent": heap["heap_percent"] if heap else None,
        })
    return result


def history_entries(nodes: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Nodes in the shape of PerfHistory.add."""
    return {n["id"]: {"name": n["name"], "metrics": {k: n.get(k) for k in HISTORY_METRICS}} for n in nodes}
