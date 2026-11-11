# Compact per-node summary for the node tiles and the nodes table, prepared from _nodes/stats (ES 9).
# The UI only renders: tier, role letters, percentages, rates and flags are computed here.

from typing import Any, Dict, List, Optional

# _nodes/stats trimmed to what the tiles / table need
NODES_STATS_METRICS = "os,jvm,fs,indices,thread_pool,indexing_pressure,process,breaker"
NODES_STATS_INDEX_METRICS = "indexing,search"  # indices stats only for the rates, not all index metrics
NODES_STATS_FILTER = [
    "cluster_name",
    "nodes.*.name", "nodes.*.ip", "nodes.*.roles", "nodes.*.timestamp",
    "nodes.*.os.cpu.percent", "nodes.*.os.cpu.load_average",
    "nodes.*.os.mem.total_in_bytes", "nodes.*.os.mem.used_in_bytes",
    "nodes.*.os.swap.total_in_bytes", "nodes.*.os.swap.used_in_bytes",
    "nodes.*.os.cgroup.memory.limit_in_bytes", "nodes.*.os.cgroup.memory.usage_in_bytes",
    "nodes.*.jvm.mem.heap_used_in_bytes", "nodes.*.jvm.mem.heap_max_in_bytes",
    "nodes.*.jvm.uptime_in_millis",
    "nodes.*.jvm.gc.collectors.old.collection_count", "nodes.*.jvm.gc.collectors.old.collection_time_in_millis",
    "nodes.*.fs.total.total_in_bytes", "nodes.*.fs.total.available_in_bytes",
    "nodes.*.indices.indexing.index_total", "nodes.*.indices.search.query_total",
    "nodes.*.thread_pool.write.queue", "nodes.*.thread_pool.write.rejected",
    "nodes.*.thread_pool.search.queue", "nodes.*.thread_pool.search.rejected",
    "nodes.*.indexing_pressure.memory.current.all_in_bytes", "nodes.*.indexing_pressure.memory.limit_in_bytes",
    "nodes.*.indexing_pressure.memory.total.coordinating_rejections",
    "nodes.*.indexing_pressure.memory.total.primary_rejections",
    "nodes.*.indexing_pressure.memory.total.replica_rejections",
    "nodes.*.process.max_file_descriptors", "nodes.*.breakers.*.tripped",
]
# Static per node (_nodes/os,jvm,process), refetched only when the node set changes
NODES_INFO_METRICS = "os,jvm,process"
NODES_INFO_FILTER = [
    "nodes.*.version", "nodes.*.os.allocated_processors", "nodes.*.os.available_processors",
    "nodes.*.jvm.using_compressed_ordinary_object_pointers", "nodes.*.jvm.version",
    "nodes.*.jvm.mem.heap_init_in_bytes", "nodes.*.jvm.mem.heap_max_in_bytes", "nodes.*.process.mlockall",
]

# Tier groups, in display order
GROUPS = ["hot", "warm", "cold", "frozen", "content", "master", "ml", "coordinating"]

# Same letters as _cat/nodes node.role
ROLE_LETTERS = {
    "data_cold": "c", "data": "d", "data_frozen": "f", "data_hot": "h", "ingest": "i", "ml": "l",
    "master": "m", "remote_cluster_client": "r", "data_content": "s", "transform": "t",
    "voting_only": "v", "data_warm": "w",
}


def node_group(roles: List[str]) -> str:
    """Hottest data tier role; data/data_content only -> content; no data role -> master, ml or coordinating."""
    for tier in ("hot", "warm", "cold", "frozen"):
        if f"data_{tier}" in roles:
            return tier
    if "data" in roles or "data_content" in roles:
        return "content"
    if "master" in roles:
        return "master"
    if "ml" in roles:
        return "ml"
    return "coordinating"  # also ingest-only / transform-only nodes


def role_letters(roles: List[str]) -> str:
    letters = sorted(ROLE_LETTERS[r] for r in roles if r in ROLE_LETTERS)
    return "".join(letters) or "-"


def _ip(value: Any) -> Optional[str]:
    """Node stats give the transport address ("1.2.3.4:9300", "[::1]:9300"): keep the address only."""
    if isinstance(value, list):
        value = value[0] if value else None
    if not value:
        return None
    host, sep, port = value.rpartition(":")
    if sep and port.isdigit() and (host.count(":") == 0 or host.endswith("]")):
        value = host
    return value.strip("[]")


def _int(value: Any) -> Optional[int]:
    """cgroup values come as strings ("max" / huge numbers when there is no limit)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def memory(os_: Dict[str, Any]) -> Dict[str, Any]:
    """Container memory (cgroup usage / limit) when the node runs with a memory limit, otherwise host RAM:
    in Docker / Kubernetes the host values say nothing about the node."""
    mem = os_.get("mem", {})
    host_total = mem.get("total_in_bytes")
    cgroup = os_.get("cgroup", {}).get("memory", {})
    limit, usage = _int(cgroup.get("limit_in_bytes")), _int(cgroup.get("usage_in_bytes"))
    if limit and usage is not None and (not host_total or limit < host_total):
        return {"mem_used": usage, "mem_total": limit, "mem_source": "container"}
    return {"mem_used": mem.get("used_in_bytes"), "mem_total": host_total, "mem_source": "host"}


def _pct(part: Optional[float], total: Optional[float]) -> Optional[float]:
    if part is None or not total:
        return None
    return round(part / total * 100, 1)


def parse_node_info(info: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """_nodes/os,jvm,process -> node id -> version, CPU cores, compressed oops, JVM version, Xms / Xmx,
    memory locked."""
    result = {}
    for node_id, n in (info.get("nodes") or {}).items():
        os_ = n.get("os", {})
        jvm = n.get("jvm", {})
        oops = jvm.get("using_compressed_ordinary_object_pointers")
        mlockall = n.get("process", {}).get("mlockall")
        result[node_id] = {
            "version": n.get("version"),
            "cpu_cores": os_.get("allocated_processors") or os_.get("available_processors"),
            "compressed_oops": None if oops is None else str(oops).lower() == "true",
            "jvm_version": jvm.get("version"),
            "heap_init": jvm.get("mem", {}).get("heap_init_in_bytes"),
            "heap_max_config": jvm.get("mem", {}).get("heap_max_in_bytes"),
            "mlockall": None if mlockall is None else str(mlockall).lower() == "true",
        }
    return result


def node_counters(stats: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Monotonic counters per node (+ ES timestamp in ms), kept for the rates of the next sample."""
    result = {}
    for node_id, n in (stats.get("nodes") or {}).items():
        indices = n.get("indices", {})
        pools = n.get("thread_pool", {})
        old_gc = n.get("jvm", {}).get("gc", {}).get("collectors", {}).get("old", {})
        pressure = n.get("indexing_pressure", {}).get("memory", {}).get("total", {})
        pressure_rejected = [pressure.get(k) for k in ("coordinating_rejections", "primary_rejections", "replica_rejections")]
        tripped = [b.get("tripped") for b in (n.get("breakers") or {}).values() if b.get("tripped") is not None]
        result[node_id] = {
            "timestamp": n.get("timestamp"),
            "index_total": indices.get("indexing", {}).get("index_total"),
            "query_total": indices.get("search", {}).get("query_total"),
            "write_rejected": pools.get("write", {}).get("rejected"),
            "search_rejected": pools.get("search", {}).get("rejected"),
            "pressure_rejected": sum(pressure_rejected) if all(v is not None for v in pressure_rejected) else None,
            "gc_old_count": old_gc.get("collection_count"),
            "gc_old_ms": old_gc.get("collection_time_in_millis"),
            "breaker_tripped": sum(tripped) if tripped else None,
        }
    return result


def _rate(cur: Dict[str, Any], prev: Optional[Dict[str, Any]], key: str) -> Optional[float]:
    """Per second, using the ES timestamps. None on the first sample, after a restart (counter went down)
    or when a value is missing."""
    if not prev:
        return None
    t1, t0, v1, v0 = cur.get("timestamp"), prev.get("timestamp"), cur.get(key), prev.get(key)
    if None in (t1, t0, v1, v0) or t1 <= t0 or v1 < v0:
        return None
    return round((v1 - v0) / ((t1 - t0) / 1000), 3)


def summarize_node(node_id: str, n: Dict[str, Any], master_id: Optional[str], info: Dict[str, Any],
                   counters: Dict[str, Any], prev_counters: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    roles = n.get("roles", [])
    os_ = n.get("os", {})
    cpu = os_.get("cpu", {})
    mem = memory(os_)
    swap = os_.get("swap", {})
    jvm = n.get("jvm", {})
    heap = jvm.get("mem", {})
    fs = n.get("fs", {}).get("total", {})
    pools = n.get("thread_pool", {})
    pressure = n.get("indexing_pressure", {}).get("memory", {})
    load = cpu.get("load_average") or {}

    disk_total = fs.get("total_in_bytes")
    disk_free = fs.get("available_in_bytes")
    disk_used = disk_total - disk_free if disk_total is not None and disk_free is not None else None

    return {
        "id": node_id,
        "name": n.get("name"),
        "ip": _ip(n.get("ip")),
        "version": info.get("version"),
        "roles": roles,
        "role_letters": role_letters(roles),
        "group": node_group(roles),
        "master": node_id == master_id,
        "uptime_ms": jvm.get("uptime_in_millis"),
        "cpu_percent": cpu.get("percent"),
        "cpu_cores": info.get("cpu_cores"),
        "load": [load.get("1m"), load.get("5m"), load.get("15m")] if load else None,
        **mem,
        "mem_percent": _pct(mem["mem_used"], mem["mem_total"]),
        "heap_used": heap.get("heap_used_in_bytes"),
        "heap_max": heap.get("heap_max_in_bytes"),
        "heap_percent": _pct(heap.get("heap_used_in_bytes"), heap.get("heap_max_in_bytes")),
        "disk_total": disk_total,
        "disk_used": disk_used,
        "disk_free": disk_free,
        "disk_percent": _pct(disk_used, disk_total),
        "swap_total": swap.get("total_in_bytes"),
        "swap_used": swap.get("used_in_bytes"),
        "compressed_oops": info.get("compressed_oops"),
        "jvm_version": info.get("jvm_version"),
        "heap_init": info.get("heap_init"),
        "heap_max_config": info.get("heap_max_config"),
        "mlockall": info.get("mlockall"),
        "max_file_descriptors": n.get("process", {}).get("max_file_descriptors"),
        # Current values
        "write_queue": pools.get("write", {}).get("queue"),
        "search_queue": pools.get("search", {}).get("queue"),
        "pressure_percent": _pct(pressure.get("current", {}).get("all_in_bytes"), pressure.get("limit_in_bytes")),
        # Rates per second since the previous sample
        "index_rate": _rate(counters, prev_counters, "index_total"),
        "search_rate": _rate(counters, prev_counters, "query_total"),
        "write_rejected_rate": _rate(counters, prev_counters, "write_rejected"),
        "search_rejected_rate": _rate(counters, prev_counters, "search_rejected"),
        "pressure_rejected_rate": _rate(counters, prev_counters, "pressure_rejected"),
        "gc_old_rate": _rate(counters, prev_counters, "gc_old_count"),
        "gc_old_time_rate": _rate(counters, prev_counters, "gc_old_ms"),  # ms spent in old GC per second
        "breaker_tripped_rate": _rate(counters, prev_counters, "breaker_tripped"),
    }


def _sum(nodes: List[Dict[str, Any]], key: str) -> Optional[float]:
    values = [n[key] for n in nodes if n.get(key) is not None]
    return round(sum(values), 3) if values else None


def cluster_totals(nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Cluster-wide sums for the health bar (CPU: average over the nodes)."""
    cpu = [n["cpu_percent"] for n in nodes if n.get("cpu_percent") is not None]
    totals = {key: _sum(nodes, key) for key in (
        "heap_used", "heap_max", "mem_used", "mem_total", "disk_used", "disk_total", "index_rate", "search_rate",
    )}
    totals["cpu_percent"] = round(sum(cpu) / len(cpu), 1) if cpu else None
    totals["heap_percent"] = _pct(totals["heap_used"], totals["heap_max"])
    totals["mem_percent"] = _pct(totals["mem_used"], totals["mem_total"])
    totals["disk_percent"] = _pct(totals["disk_used"], totals["disk_total"])
    return totals


def summarize(stats: Dict[str, Any], master_id: Optional[str], node_info: Dict[str, Dict[str, Any]],
              prev_counters: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Nodes sorted by name, cluster totals, flags (names of nodes with swap on / compressed oops off)
    and the counters to pass as `prev_counters` with the next sample."""
    counters = node_counters(stats)
    prev_counters = prev_counters or {}
    nodes = [
        summarize_node(node_id, n, master_id, node_info.get(node_id, {}), counters[node_id], prev_counters.get(node_id))
        for node_id, n in (stats.get("nodes") or {}).items()
    ]
    nodes.sort(key=lambda x: (x["name"] or "").lower())
    return {
        "cluster_name": stats.get("cluster_name"),
        "nodes": nodes,
        "totals": cluster_totals(nodes),
        "flags": {
            "swap_on": [x["name"] for x in nodes if x["swap_total"]],
            "compressed_oops_off": [x["name"] for x in nodes if x["compressed_oops"] is False],
            "compressed_oops_unknown": [x["name"] for x in nodes if x["compressed_oops"] is None],
        },
        "counters": counters,
    }
