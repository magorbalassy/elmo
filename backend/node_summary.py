# Compact per-node summary for the node tiles, prepared from _nodes/stats (ES 9).
# The UI only renders: tier, role letters, percentages and flags are computed here.

from typing import Any, Dict, List, Optional

# _nodes/stats trimmed to what the tiles need
NODES_STATS_METRICS = "os,jvm,fs"
NODES_STATS_FILTER = [
    "cluster_name",
    "nodes.*.name", "nodes.*.ip", "nodes.*.roles",
    "nodes.*.os.cpu.percent", "nodes.*.os.cpu.load_average",
    "nodes.*.os.mem.total_in_bytes", "nodes.*.os.mem.used_in_bytes",
    "nodes.*.os.swap.total_in_bytes", "nodes.*.os.swap.used_in_bytes",
    "nodes.*.jvm.mem.heap_used_in_bytes", "nodes.*.jvm.mem.heap_max_in_bytes",
    "nodes.*.fs.total.total_in_bytes", "nodes.*.fs.total.available_in_bytes",
]
NODES_JVM_FILTER = ["nodes.*.jvm.using_compressed_ordinary_object_pointers"]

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


def _pct(part: Optional[float], total: Optional[float]) -> Optional[float]:
    if part is None or not total:
        return None
    return round(part / total * 100, 1)


def summarize_node(node_id: str, n: Dict[str, Any], master_id: Optional[str],
                   compressed_oops: Optional[bool]) -> Dict[str, Any]:
    roles = n.get("roles", [])
    os_ = n.get("os", {})
    cpu = os_.get("cpu", {})
    mem = os_.get("mem", {})
    swap = os_.get("swap", {})
    heap = n.get("jvm", {}).get("mem", {})
    fs = n.get("fs", {}).get("total", {})
    load = cpu.get("load_average") or {}

    disk_total = fs.get("total_in_bytes")
    disk_free = fs.get("available_in_bytes")
    disk_used = disk_total - disk_free if disk_total is not None and disk_free is not None else None

    return {
        "id": node_id,
        "name": n.get("name"),
        "ip": _ip(n.get("ip")),
        "roles": roles,
        "role_letters": role_letters(roles),
        "group": node_group(roles),
        "master": node_id == master_id,
        "cpu_percent": cpu.get("percent"),
        "load": [load.get("1m"), load.get("5m"), load.get("15m")] if load else None,
        "mem_used": mem.get("used_in_bytes"),
        "mem_total": mem.get("total_in_bytes"),
        "mem_percent": _pct(mem.get("used_in_bytes"), mem.get("total_in_bytes")),
        "heap_used": heap.get("heap_used_in_bytes"),
        "heap_max": heap.get("heap_max_in_bytes"),
        "heap_percent": _pct(heap.get("heap_used_in_bytes"), heap.get("heap_max_in_bytes")),
        "disk_total": disk_total,
        "disk_used": disk_used,
        "disk_free": disk_free,
        "disk_percent": _pct(disk_used, disk_total),
        "swap_total": swap.get("total_in_bytes"),
        "swap_used": swap.get("used_in_bytes"),
        "compressed_oops": compressed_oops,
    }


def summarize(stats: Dict[str, Any], master_id: Optional[str], oops: Dict[str, bool]) -> Dict[str, Any]:
    """Nodes sorted by name, plus cluster-wide flags (names of nodes with swap on / compressed oops off)."""
    nodes = [
        summarize_node(node_id, n, master_id, oops.get(node_id))
        for node_id, n in (stats.get("nodes") or {}).items()
    ]
    nodes.sort(key=lambda x: (x["name"] or "").lower())
    return {
        "cluster_name": stats.get("cluster_name"),
        "nodes": nodes,
        "flags": {
            "swap_on": [x["name"] for x in nodes if x["swap_total"]],
            "compressed_oops_off": [x["name"] for x in nodes if x["compressed_oops"] is False],
            "compressed_oops_unknown": [x["name"] for x in nodes if x["compressed_oops"] is None],
        },
    }
