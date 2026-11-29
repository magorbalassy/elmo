# Health advisor: Elmo's own checks over the collected samples (nodes, health, shards and the advisor sample:
# health report, cluster settings, ILM errors, voting exclusions) plus the Elasticsearch health report
# indicators. Fixed thresholds. Each check covers the whole cluster and names the affected nodes / items.

import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import ilm_summary

GB = 1024 ** 3
# Thresholds (fixed)
OOPS_HEAP = 31 * GB          # heap above this without known compressed oops info
MIN_FILE_DESCRIPTORS = 65535
SHARD_CAPACITY_WARN = 80     # % of max_shards_per_node x data nodes
SHARD_CAPACITY_CRIT = 95
LARGE_SHARD = 50 * GB
SMALL_PRIMARY = 5 * GB       # average primary below this in an index with several primaries
NODE_SHARDS_WARN = 80        # % of max_shards_per_node on one data node
EMPTY_INDEX_DAYS = 7
HEAP_HIGH = 85               # %
PENDING_TASK_MS = 30_000
EXPIRY_WARN_DAYS = 30        # certificates / license
EXPIRY_CRIT_DAYS = 7
SLM_STALE_HOURS = 24         # SLM policy without a successful snapshot for longer
DAY_MS = 86_400_000
# Lists in a finding are cut after this many entries (the count covers all)
MAX_ITEMS = 50

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
HEALTH_SEVERITY = {"red": "critical", "yellow": "warning", "unknown": "info"}
DEFAULT_WATERMARKS = {"low": "85%", "high": "90%", "flood_stage": "95%"}
DEFAULT_MAX_SHARDS_PER_NODE = 1000

CATEGORIES = {
    "node": "Node setup",
    "disk": "Disk & shards",
    "masters": "Masters & settings",
    "load": "Load",
    "security": "Certificates & license",
    "snapshots": "Snapshots",
    "jobs": "Jobs",
    "templates": "Mappings & templates",
    "es":"Elasticsearch health report",
}


def flatten(tree: Any, prefix: str = "") -> Dict[str, Any]:
    """Nested settings -> flat keys ("cluster.routing.allocation.disk.watermark.low")."""
    if not isinstance(tree, dict):
        return {prefix: tree} if prefix else {}
    result: Dict[str, Any] = {}
    for key, value in tree.items():
        result.update(flatten(value, f"{prefix}.{key}" if prefix else key))
    return result


def effective_settings(settings: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Defaults, overridden by persistent, overridden by transient (as Elasticsearch applies them)."""
    settings = settings or {}
    return {**flatten(settings.get("defaults")), **flatten(settings.get("persistent")), **flatten(settings.get("transient"))}


_UNITS = {"b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": GB, "tb": 1024 ** 4, "pb": 1024 ** 5}


def parse_bytes(value: Any) -> Optional[int]:
    """"500gb" / "100MB" / "1024" -> bytes; "-1" or invalid -> None."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmgtp]?b)?\s*", str(value).lower())
    if not m:
        return None
    return int(float(m.group(1)) * _UNITS[m.group(2) or "b"])


def required_free(watermark: Any, headroom: Any, total: int) -> Optional[float]:
    """Free bytes a node must keep for a watermark: "85%" / "0.85" -> total x 15% (but at most the max headroom
    when one applies), "500gb" -> 500gb free."""
    text = str(watermark).strip()
    ratio = None
    if text.endswith("%"):
        try:
            ratio = float(text[:-1]) / 100
        except ValueError:
            return None
    else:
        try:
            ratio = float(text)
        except ValueError:
            ratio = None
    if ratio is not None and ratio <= 1:
        free = total * (1 - ratio)
        cap = parse_bytes(headroom) if headroom not in (None, "-1") else None
        return round(min(free, cap) if cap is not None else free)
    return parse_bytes(text)


def _check(id_: str, category: str, title: str, severity: str, failed: bool, summary: str, threshold: str = "",
           nodes: Optional[List[str]] = None, items: Optional[List[str]] = None, link: Optional[str] = None,
           unknown: bool = False) -> Dict[str, Any]:
    nodes, items = nodes or [], items or []
    return {
        "id": id_, "category": category, "title": title, "severity": severity,
        "status": "unknown" if unknown else "fail" if failed else "pass",
        "summary": summary, "threshold": threshold,
        "nodes": nodes[:MAX_ITEMS], "nodes_total": len(nodes),
        "items": items[:MAX_ITEMS], "items_total": len(items),
        "link": link,
    }


def _unknown(id_: str, category: str, title: str, severity: str, why: str, threshold: str = "") -> Dict[str, Any]:
    return _check(id_, category, title, severity, False, why, threshold, unknown=True)


def _gb(value: Optional[float]) -> str:
    return "-" if value is None else f"{value / GB:.1f} GB"


def _is_data(node: Dict[str, Any]) -> bool:
    return any(r == "data" or r.startswith("data_") for r in node.get("roles") or [])


def _frozen_only(node: Dict[str, Any]) -> bool:
    data_roles = [r for r in node.get("roles") or [] if r == "data" or r.startswith("data_")]
    return data_roles == ["data_frozen"]


def node_checks(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    c = "node"
    oops_off = [n["name"] for n in nodes if n.get("compressed_oops") is False]
    big_unknown = [n["name"] for n in nodes if n.get("compressed_oops") is None and (n.get("heap_max") or 0) > OOPS_HEAP]
    bad = oops_off + big_unknown
    checks = [_check(
        "compressed_oops", c, "Compressed oops off", "warning", bool(bad),
        f"{len(bad)} node(s) without compressed object pointers: the heap is too large and wastes memory"
        if bad else "Compressed oops on (or heap under 31 GB) on all nodes",
        "compressed oops off, or heap > 31 GB when unknown", bad)]

    swap = [n["name"] for n in nodes if n.get("swap_total") and n.get("mlockall") is not True]
    checks.append(_check(
        "swap", c, "Swap on, memory not locked", "warning", bool(swap),
        f"{len(swap)} node(s) can swap the heap out (swap on, bootstrap.memory_lock off)"
        if swap else "No node can swap the heap out", "swap > 0 and mlockall off", swap))

    xms = [f"{n['name']} (Xms {_gb(n.get('heap_init'))}, Xmx {_gb(n.get('heap_max_config'))})" for n in nodes
           if n.get("heap_init") and n.get("heap_max_config") and n["heap_init"] != n["heap_max_config"]]
    checks.append(_check(
        "heap_xms_xmx", c, "Xms different from Xmx", "warning", bool(xms),
        f"{len(xms)} node(s) start with a smaller heap than their maximum (heap resizes cause pauses)"
        if xms else "Xms equals Xmx on all nodes", "Xms != Xmx",
        [x.split(" (")[0] for x in xms], xms))

    fds = [n for n in nodes if n.get("max_file_descriptors") is not None and 0 <= n["max_file_descriptors"] < MIN_FILE_DESCRIPTORS]
    checks.append(_check(
        "file_descriptors", c, "Low file descriptor limit", "warning", bool(fds),
        f"{len(fds)} node(s) with a file descriptor limit under {MIN_FILE_DESCRIPTORS:,}"
        if fds else f"File descriptor limit at least {MIN_FILE_DESCRIPTORS:,} on all nodes",
        f"< {MIN_FILE_DESCRIPTORS:,}", [n["name"] for n in fds],
        [f"{n['name']}: {n['max_file_descriptors']:,}" for n in fds]))

    for key, id_, title, severity in (("version", "es_versions", "Mixed Elasticsearch versions", "warning"),
                                      ("jvm_version", "jvm_versions", "Mixed JVM versions", "info")):
        groups: Dict[str, List[str]] = {}
        for n in nodes:
            if n.get(key):
                groups.setdefault(n[key], []).append(n["name"])
        mixed = len(groups) > 1
        checks.append(_check(
            id_, c, title, severity, mixed,
            f"{len(groups)} versions: " + ", ".join(f"{v} ({len(ns)})" for v, ns in sorted(groups.items()))
            if mixed else f"All nodes on {next(iter(groups), '?')}", "more than one version",
            [], [f"{v}: {', '.join(ns[:10])}{' ...' if len(ns) > 10 else ''}" for v, ns in sorted(groups.items())] if mixed else []))
    return checks


DISK_PREFIX = "cluster.routing.allocation.disk."


def watermarks(s: Dict[str, Any]) -> Dict[str, Any]:
    """Low / high / flood stage watermark of the effective settings `s` (the defaults when not set)."""
    return {lv: s.get(DISK_PREFIX + f"watermark.{lv}", DEFAULT_WATERMARKS[lv]) for lv in DEFAULT_WATERMARKS}


def disk_level(node: Dict[str, Any], s: Dict[str, Any]) -> Optional[str]:
    """Highest watermark ("flood_stage", "high", "low") a data node's disk is over, None when under all of them or
    not a data node (frozen-only nodes don't count)."""
    total, free = node.get("disk_total"), node.get("disk_free")
    if not _is_data(node) or _frozen_only(node) or not total or free is None:
        return None
    marks = watermarks(s)
    for lv in ("flood_stage", "high", "low"):
        need = required_free(marks[lv], s.get(DISK_PREFIX + f"watermark.{lv}.max_headroom"), total)
        if need is not None and free < need:
            return lv
    return None


def node_flags(nodes: List[Dict[str, Any]], settings: Optional[Dict[str, Any]]) -> Dict[str, List[Dict[str, str]]]:
    """Problems per node id for the node tiles / table: heap above HEAP_HIGH, disk over a watermark (the default
    watermarks while the cluster settings are not known), rejections and circuit breaker trips since the last
    sample. Each flag: kind, level (warn / danger), text."""
    s = effective_settings(settings)
    result: Dict[str, List[Dict[str, str]]] = {}
    for n in nodes:
        flags = []
        if (n.get("heap_percent") or 0) > HEAP_HIGH:
            flags.append({"kind": "heap", "level": "warn", "text": f"Heap {n['heap_percent']}% (over {HEAP_HIGH}%)"})
        lv = disk_level(n, s)
        if lv:
            flags.append({"kind": "disk", "level": "warn" if lv == "low" else "danger",
                          "text": f"Disk over the {lv.replace('_', ' ')} watermark"})
        rates = {k: n.get(f"{k}_rejected_rate") or 0 for k in ("write", "search", "pressure")}
        if any(v > 0 for v in rates.values()):
            names = {"write": "write", "search": "search", "pressure": "indexing pressure"}
            flags.append({"kind": "rejections", "level": "danger",
                          "text": "Rejections: " + ", ".join(f"{names[k]} {v:g}/s" for k, v in rates.items() if v > 0)})
        if (n.get("breaker_tripped_rate") or 0) > 0:
            flags.append({"kind": "breaker", "level": "danger", "text": f"Circuit breaker trips {n['breaker_tripped_rate']:g}/s"})
        if flags:
            result[n["id"]] = flags
    return result


def disk_checks(nodes: List[Dict[str, Any]], health: Optional[Dict[str, Any]], shards: Optional[Dict[str, Any]],
                settings: Optional[Dict[str, Any]], ilm: Any, errors: Dict[str, str],
                indices: Optional[Dict[str, Any]] = None, now_ms: int = 0) -> List[Dict[str, Any]]:
    c = "disk"
    checks: List[Dict[str, Any]] = []
    if settings is None:
        why = f"Cluster settings not available: {errors.get('settings', 'not collected yet')}"
        for id_, title, sev in (("disk_thresholds", "Disk thresholds disabled", "warning"),
                                ("disk_low", "Disk over the low watermark", "warning"),
                                ("disk_high", "Disk over the high watermark", "critical"),
                                ("disk_flood", "Disk over the flood stage watermark", "critical"),
                                ("shard_capacity", "Shards near the cluster limit", "warning"),
                                ("node_shards", "Data nodes near the shard limit", "warning")):
            checks.append(_unknown(id_, c, title, sev, why))
    else:
        s = effective_settings(settings)
        prefix = "cluster.routing.allocation.disk."
        enabled = str(s.get(prefix + "threshold_enabled", "true")).lower() != "false"
        checks.append(_check(
            "disk_thresholds", c, "Disk thresholds disabled", "warning", not enabled,
            "cluster.routing.allocation.disk.threshold_enabled is false: Elasticsearch ignores the watermarks and can fill disks completely"
            if not enabled else "Disk watermarks are in effect", "threshold_enabled = false"))
        levels: Dict[str, List[Dict[str, Any]]] = {"flood_stage": [], "high": [], "low": []}
        marks = watermarks(s)
        for n in nodes:
            lv = disk_level(n, s)
            if lv:
                levels[lv].append(n)
        for lv, id_, title, sev, effect in (
                ("low", "disk_low", "Disk over the low watermark", "warning", "no new shards are allocated to them"),
                ("high", "disk_high", "Disk over the high watermark", "critical", "shards are moved away from them"),
                ("flood_stage", "disk_flood", "Disk over the flood stage watermark", "critical",
                 "their indices are made read-only")):
            hit = levels[lv]
            checks.append(_check(
                id_, c, title, sev, bool(hit),
                f"{len(hit)} data node(s): {effect}" if hit else f"No data node over the {lv.replace('_', ' ')} watermark",
                f"{lv.replace('_', ' ')} watermark: {marks[lv]}", [n["name"] for n in hit],
                [f"{n['name']}: {n.get('disk_percent')}% used, {_gb(n.get('disk_free'))} free" for n in hit]))

        limit_per_node = s.get("cluster.max_shards_per_node", DEFAULT_MAX_SHARDS_PER_NODE)
        try:
            limit_per_node = int(limit_per_node)
        except (TypeError, ValueError):
            limit_per_node = DEFAULT_MAX_SHARDS_PER_NODE
        data_nodes = [n for n in nodes if _is_data(n) and not _frozen_only(n)]
        if health is None or not data_nodes:
            checks.append(_unknown("shard_capacity", c, "Shards near the cluster limit", "warning",
                                   "Cluster health or node stats not available"))
        else:
            count = sum(health.get(k) or 0 for k in ("active_shards", "initializing_shards", "unassigned_shards"))
            limit = limit_per_node * len(data_nodes)
            pct = round(count / limit * 100, 1) if limit else 0
            sev = "critical" if pct > SHARD_CAPACITY_CRIT else "warning"
            checks.append(_check(
                "shard_capacity", c, "Shards near the cluster limit", sev, pct > SHARD_CAPACITY_WARN,
                f"{count:,} shards of {limit:,} allowed ({pct}%): new indices fail at the limit",
                f"> {SHARD_CAPACITY_WARN}% warning, > {SHARD_CAPACITY_CRIT}% critical "
                f"(cluster.max_shards_per_node {limit_per_node:,} x {len(data_nodes)} data nodes)", link="shards"))
        checks.append(node_shard_check(data_nodes, shards, limit_per_node, errors))

    if shards is None:
        checks.append(_unknown("large_shards", c, "Shards larger than 50 GB", "warning",
                               f"Shard data not available: {errors.get('shards', 'not collected yet')}"))
    else:
        large = sorted((x for x in shards.get("all") or [] if x.get("prirep") == "p" and (x.get("store") or 0) > LARGE_SHARD),
                       key=lambda x: x.get("store") or 0, reverse=True)
        checks.append(_check(
            "large_shards", c, "Shards larger than 50 GB", "warning", bool(large),
            f"{len(large)} primary shard(s) over 50 GB: slow recoveries and relocations" if large
            else "No primary shard over 50 GB", "> 50 GB per primary shard", [],
            [f"{x['index']} [{x['shard']}]: {_gb(x.get('store'))}" for x in large], link="shards"))

    checks += index_shard_checks(indices, errors, now_ms)
    checks += ilm_checks(ilm, errors)
    return checks


def node_shard_check(data_nodes: List[Dict[str, Any]], shards: Optional[Dict[str, Any]], limit_per_node: int,
                     errors: Dict[str, str]) -> Dict[str, Any]:
    """Data nodes (not frozen-only) holding more than NODE_SHARDS_WARN % of cluster.max_shards_per_node."""
    id_, title = "node_shards", "Data nodes near the shard limit"
    if shards is None:
        return _unknown(id_, "disk", title, "warning", f"Shard data not available: {errors.get('shards', 'not collected yet')}")
    per_node = shards.get("per_node") or {}
    counts = {n["name"]: sum((per_node.get(n["name"]) or {}).values()) for n in data_nodes}
    over = sorted((name for name, k in counts.items() if limit_per_node and k / limit_per_node * 100 > NODE_SHARDS_WARN),
                  key=lambda name: counts[name], reverse=True)
    return _check(
        id_, "disk", title, "warning", bool(over),
        f"{len(over)} data node(s) hold over {NODE_SHARDS_WARN}% of cluster.max_shards_per_node" if over
        else f"No data node over {NODE_SHARDS_WARN}% of cluster.max_shards_per_node",
        f"> {NODE_SHARDS_WARN}% of cluster.max_shards_per_node ({limit_per_node:,}) on one data node", over,
        [f"{name}: {counts[name]:,} shards" for name in over], link="shards")


def index_shard_checks(indices: Optional[Dict[str, Any]], errors: Dict[str, str], now_ms: int) -> List[Dict[str, Any]]:
    """Indices with several primaries averaging below SMALL_PRIMARY, and empty indices older than EMPTY_INDEX_DAYS
    (not data stream write indices, not system / hidden)."""
    c = "disk"
    small_title = "Too many primaries for the size"
    empty_title = "Empty indices"
    if indices is None:
        why = f"Index data not available: {errors.get('indices', 'not collected yet')}"
        return [_unknown("small_primaries", c, small_title, "info", why), _unknown("empty_indices", c, empty_title, "info", why)]
    user = [i for i in indices.get("indices") or [] if not i.get("system")]
    small = sorted(((i, i["pri_store"] / i["pri"]) for i in user
                    if (i.get("pri") or 0) > 1 and i.get("pri_store") is not None and i["pri_store"] / i["pri"] < SMALL_PRIMARY),
                   key=lambda x: x[0]["pri"], reverse=True)
    cutoff = now_ms - EMPTY_INDEX_DAYS * DAY_MS
    empty = sorted((i for i in user if i.get("docs") == 0 and (i.get("pri") or 0) > 0 and not i.get("is_write")
                    and i.get("created") is not None and i["created"] < cutoff), key=lambda i: i["created"])
    return [
        _check("small_primaries", c, small_title, "info", bool(small),
               f"{len(small)} index(es) split into several primaries averaging under 5 GB: each shard costs heap and "
               "cluster state, one primary would do" if small else "No index with several small primaries",
               "> 1 primary and < 5 GB per primary on average", [],
               [f"{i['index']}: {i['pri']} primaries, {_gb(avg)} each" for i, avg in small], link="indices"),
        _check("empty_indices", c, empty_title, "info", bool(empty),
               f"{len(empty)} index(es) without documents for over {EMPTY_INDEX_DAYS} days still hold shards" if empty
               else f"No empty index older than {EMPTY_INDEX_DAYS} days",
               f"0 documents, created over {EMPTY_INDEX_DAYS} days ago (not data stream write indices, not system)", [],
               [f"{i['index']}: {i['pri']} primaries, created "
                f"{datetime.fromtimestamp(i['created'] / 1000).strftime('%Y-%m-%d')}" for i in empty], link="indices"),
    ]


def ilm_checks(ilm: Optional[Dict[str, Any]], errors: Dict[str, str]) -> List[Dict[str, Any]]:
    """Indices in the ILM ERROR step, and indices in the same step longer than ilm_summary.STUCK_HOURS (except the
    steps that wait by design)."""
    c, hours = "disk", ilm_summary.STUCK_HOURS
    if ilm is None:
        why = f"ILM explain not available: {errors.get('ilm', 'not collected yet')}"
        return [_unknown("ilm_errors", c, "ILM errors", "warning", why),
                _unknown("ilm_stuck", c, f"ILM step longer than {hours}h", "warning", why),
                _unknown("ilm_stopped", c, "ILM not running", "warning", why)]
    indices = ilm.get("indices") or []
    failed = [i for i in indices if i["problem"] == "error"]
    stuck = [i for i in indices if i["problem"] == "stuck"]
    mode = ilm.get("operation_mode")
    stopped = bool(indices) and mode not in (None, "RUNNING")
    return [
        _check("ilm_stopped", c, "ILM not running", "warning", stopped,
               f"ILM is {mode}: no index moves to its next lifecycle step" if stopped else f"ILM is {mode or 'unknown'}",
               "operation mode not RUNNING while indices are managed", link="ilm"),
        _check("ilm_errors", c, "ILM errors", "warning", bool(failed),
               f"{len(failed)} index(es) stuck in the ILM ERROR step" if failed else "No index in the ILM ERROR step",
               "step = ERROR", [],
               [f"{i['index']}: {i['policy'] or '-'} / {i['phase'] or '-'} / {i['failed_step'] or '-'}"
                f"{': ' + i['reason'] if i['reason'] else ''}" for i in failed[:MAX_ITEMS]], link="ilm"),
        _check("ilm_stuck", c, f"ILM step longer than {hours}h", "warning", bool(stuck),
               f"{len(stuck)} index(es) in the same ILM step for more than {hours}h" if stuck
               else f"No index in the same ILM step for more than {hours}h",
               f"same step > {hours}h (not waiting for rollover or the next phase)", [],
               [f"{i['index']}: {i['policy'] or '-'} / {i['phase'] or '-'} / {i['action'] or '-'} / {i['step'] or '-'}"
                f" for {round(i['in_step_ms'] / 3600_000)}h{': ' + i['reason'] if i['reason'] else ''}"
                for i in stuck[:MAX_ITEMS]], link="ilm"),
    ]


def master_checks(nodes: List[Dict[str, Any]], settings: Optional[Dict[str, Any]], voting: Any,
                  errors: Dict[str, str]) -> List[Dict[str, Any]]:
    c = "masters"
    masters = [n["name"] for n in nodes if "master" in (n.get("roles") or [])]
    checks = [
        _check("masters_few", c, "Fewer than 3 master-eligible nodes", "warning", len(masters) < 3,
               f"{len(masters)} master-eligible node(s): losing one stops the cluster" if len(masters) < 3
               else f"{len(masters)} master-eligible nodes", "< 3", masters),
        _check("masters_even", c, "Even number of master-eligible nodes", "info", len(masters) > 0 and len(masters) % 2 == 0,
               f"{len(masters)} master-eligible nodes: one of them adds no fault tolerance" if len(masters) % 2 == 0
               else f"{len(masters)} master-eligible nodes (odd)", "even count", masters if len(masters) % 2 == 0 else []),
    ]
    if settings is None:
        checks.append(_unknown("transient_settings", c, "Transient cluster settings", "warning",
                               f"Cluster settings not available: {errors.get('settings', 'not collected yet')}"))
    else:
        transient = sorted(flatten(settings.get("transient")).items())
        checks.append(_check(
            "transient_settings", c, "Transient cluster settings", "warning", bool(transient),
            f"{len(transient)} transient setting(s): deprecated, lost on a full cluster restart; use persistent ones"
            if transient else "No transient cluster settings", "any transient setting", [],
            [f"{k} = {v}" for k, v in transient]))
    if voting is None:
        checks.append(_unknown("voting_exclusions", c, "Voting configuration exclusions", "warning",
                               f"Cluster state not available: {errors.get('voting', 'not collected yet')}"))
    else:
        names = [v.get("node_name") or v.get("node_id") for v in voting]
        checks.append(_check(
            "voting_exclusions", c, "Voting configuration exclusions", "warning", bool(names),
            f"{len(names)} node(s) excluded from voting (left over after maintenance?)" if names
            else "No voting configuration exclusions", "any exclusion", [], names))
    return checks


def load_checks(nodes: List[Dict[str, Any]], health: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    c = "load"
    heap = [n for n in nodes if (n.get("heap_percent") or 0) > HEAP_HIGH]
    checks = [_check("heap_high", c, "Heap above 85%", "warning", bool(heap),
                     f"{len(heap)} node(s) with high heap use" if heap else "Heap under 85% on all nodes",
                     f"> {HEAP_HIGH}% (at the last sample)", [n["name"] for n in heap],
                     [f"{n['name']}: {n['heap_percent']}%" for n in heap])]
    rejected = []
    for n in nodes:
        rates = {k: n.get(f"{k}_rejected_rate") for k in ("write", "search", "pressure")}
        if any((v or 0) > 0 for v in rates.values()):
            rejected.append((n, rates))
    checks.append(_check(
        "rejections", c, "Rejections", "warning", bool(rejected),
        f"{len(rejected)} node(s) rejected requests since the last sample" if rejected
        else "No rejections since the last sample", "> 0 /s (write / search thread pool, indexing pressure)",
        [n["name"] for n, _ in rejected],
        [f"{n['name']}: " + ", ".join(f"{k} {v:g}/s" for k, v in r.items() if (v or 0) > 0) for n, r in rejected]))
    trips = [n for n in nodes if (n.get("breaker_tripped_rate") or 0) > 0]
    checks.append(_check(
        "breaker_trips", c, "Circuit breaker trips", "warning", bool(trips),
        f"{len(trips)} node(s) tripped a circuit breaker since the last sample" if trips
        else "No circuit breaker trips since the last sample", "> 0 /s", [n["name"] for n in trips],
        [f"{n['name']}: {n['breaker_tripped_rate']:g}/s" for n in trips]))
    if health is None:
        checks.append(_unknown("pending_tasks", c, "Slow pending cluster tasks", "warning", "Cluster health not available"))
    else:
        wait = health.get("task_max_waiting_in_queue_millis") or 0
        checks.append(_check(
            "pending_tasks", c, "Slow pending cluster tasks", "warning", wait > PENDING_TASK_MS,
            f"The oldest of {health.get('number_of_pending_tasks', 0)} pending cluster task(s) waits {wait / 1000:.0f}s: "
            "the master is overloaded" if wait > PENDING_TASK_MS
            else f"{health.get('number_of_pending_tasks', 0)} pending cluster task(s), oldest {wait / 1000:.0f}s",
            f"oldest > {PENDING_TASK_MS // 1000}s"))
    return checks


def _parse_time(value: Any) -> Optional[int]:
    """ISO time ("2027-01-01T00:00:00.000Z") -> epoch ms."""
    try:
        return round(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def summarize_certificates(raw: Any, now_ms: int) -> List[Dict[str, Any]]:
    """Certificates of the answering node, one entry per certificate (the same one in several keystores / paths
    once), soonest expiry first, with the days left."""
    seen: Dict[Any, Dict[str, Any]] = {}
    for c in raw or []:
        key = (c.get("serial_number"), c.get("subject_dn"))
        expiry = _parse_time(c.get("expiry"))
        entry = seen.setdefault(key, {
            "subject": c.get("subject_dn"), "issuer": c.get("issuer"), "serial": c.get("serial_number"),
            "expiry": expiry, "days_left": None if expiry is None else int((expiry - now_ms) // DAY_MS),
            "has_private_key": False, "sources": []})
        entry["has_private_key"] = entry["has_private_key"] or bool(c.get("has_private_key"))
        source = c.get("path") + (f" ({c['alias']})" if c.get("alias") else "") if c.get("path") else c.get("alias")
        if source and source not in entry["sources"]:
            entry["sources"].append(source)
    return sorted(seen.values(), key=lambda e: e["expiry"] if e["expiry"] is not None else float("inf"))


def summarize_license(raw: Any, now_ms: int) -> Optional[Dict[str, Any]]:
    lic = (raw or {}).get("license") if isinstance(raw, dict) else None
    if not lic:
        return None
    expiry = _ms_int(lic.get("expiry_date_in_millis"))
    return {"type": lic.get("type"), "status": lic.get("status"), "issued_to": lic.get("issued_to"),
            "expiry": expiry, "days_left": None if expiry is None else int((expiry - now_ms) // DAY_MS)}


def _ms_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _expiry_severity(days: int) -> str:
    return "critical" if days < EXPIRY_CRIT_DAYS else "warning"


def security_checks(certificates: Optional[List[Dict[str, Any]]], license_: Optional[Dict[str, Any]],
                    errors: Dict[str, str]) -> List[Dict[str, Any]]:
    c = "security"
    threshold = f"< {EXPIRY_WARN_DAYS} days warning, < {EXPIRY_CRIT_DAYS} days or expired critical"
    checks = []
    if certificates is None:
        checks.append(_unknown("cert_expiry", c, "Certificates expiring", "warning",
                               f"Certificates not available: {errors.get('certificates', 'not collected yet')}", threshold))
    else:
        soon = [x for x in certificates if x["days_left"] is not None and x["days_left"] < EXPIRY_WARN_DAYS]
        worst = min((x["days_left"] for x in soon), default=None)
        checks.append(_check(
            "cert_expiry", c, "Certificates expiring", _expiry_severity(worst) if worst is not None else "warning",
            bool(soon),
            f"{len(soon)} certificate(s) expire within {EXPIRY_WARN_DAYS} days (or already expired): TLS connections fail after"
            if soon else (f"{len(certificates)} certificate(s), none expiring within {EXPIRY_WARN_DAYS} days"
                          if certificates else "No TLS certificates configured (TLS off)"),
            threshold, [],
            [f"{x['subject']}: " + (f"expired {-x['days_left']} day(s) ago" if x["days_left"] < 0 else f"{x['days_left']} day(s) left")
             + (f" - {', '.join(x['sources'])}" if x["sources"] else "") for x in soon]))
    if license_ is None:
        checks.append(_unknown("license_expiry", c, "License expiring", "warning",
                               f"License not available: {errors.get('license', 'not collected yet')}", threshold))
    else:
        days = license_["days_left"]
        # basic licenses do not expire (no expiry date, or one far in the future)
        failed = days is not None and days < EXPIRY_WARN_DAYS
        checks.append(_check(
            "license_expiry", c, "License expiring", _expiry_severity(days) if failed else "warning", failed,
            (f"The {license_['type']} license expired {-days} day(s) ago" if days < 0 else
             f"The {license_['type']} license expires in {days} day(s): paid features stop after") if failed
            else f"{(license_['type'] or '?').capitalize()} license, status {license_['status']}"
                 + (f", {days} days left" if days is not None and days < 3650 else ", no expiry"),
            threshold))
    return checks


def snapshot_checks(snapshots: Optional[Dict[str, Any]], errors: Dict[str, str], now_ms: int) -> List[Dict[str, Any]]:
    c = "snapshots"
    stale_ms = SLM_STALE_HOURS * 3_600_000
    policies = (snapshots or {}).get("policies")
    if policies is None:
        why = (snapshots or {}).get("errors", {}).get("policies") or errors.get("snapshots", "not collected yet")
        return [_unknown(id_, c, title, "warning", f"SLM policies not available: {why}")
                for id_, title in (("slm_failing", "SLM policy failing"),
                                   ("slm_stale", f"No successful SLM snapshot in {SLM_STALE_HOURS}h"),
                                   ("slm_stopped", "SLM not running"))]
    failing = [p for p in policies if p["failing"]]
    stale = [p for p in policies if p["last_success_at"] is not None and now_ms - p["last_success_at"] > stale_ms]
    mode = snapshots.get("slm_mode")
    return [
        _check("slm_failing", c, "SLM policy failing", "warning", bool(failing),
               f"The last run of {len(failing)} SLM policy(ies) failed" if failing
               else (f"{len(policies)} SLM policy(ies), no failed last run" if policies else "No SLM policies"),
               "last failure newer than the last success", [],
               [f"{p['name']}: {(p['last_failure_details'] or 'failed')[:300]}" for p in failing], link="snapshots"),
        _check("slm_stale", c, f"No successful SLM snapshot in {SLM_STALE_HOURS}h", "warning", bool(stale),
               f"{len(stale)} SLM policy(ies) without a successful snapshot for over {SLM_STALE_HOURS}h" if stale
               else f"Every SLM policy had a successful snapshot in the last {SLM_STALE_HOURS}h" if policies
               else "No SLM policies",
               f"last success > {SLM_STALE_HOURS}h ago (policies that ran successfully at least once)", [],
               [f"{p['name']}: last success {(now_ms - p['last_success_at']) // 3_600_000}h ago" for p in stale],
               link="snapshots"),
        _check("slm_stopped", c, "SLM not running", "warning", bool(policies) and mode not in (None, "RUNNING"),
               f"SLM is {mode}: no scheduled snapshots are taken" if policies and mode not in (None, "RUNNING")
               else f"SLM is {mode or 'unknown'}", "operation mode not RUNNING while policies exist", link="snapshots"),
    ]


def template_checks(templates: Optional[Dict[str, Any]], errors: Dict[str, str]) -> List[Dict[str, Any]]:
    """Legacy (_template) index templates, except the built-in ones (name starting with a dot)."""
    id_, title = "legacy_templates", "Legacy index templates"
    if templates is None:
        return [_unknown(id_, "templates", title, "info",
                         f"Templates not available: {errors.get('legacy_templates', 'not collected yet')}")]
    legacy = sorted(name for name in templates if not name.startswith("."))
    return [_check(
        id_, "templates", title, "info", bool(legacy),
        f"{len(legacy)} legacy template(s): deprecated, composable templates (_index_template) take precedence "
        "over them" if legacy else "No legacy index templates", "any _template, built-in ones (.name) excluded", [],
        [f"{name}: {', '.join((templates[name] or {}).get('index_patterns') or [])}" for name in legacy])]


JOB_CHECKS = (
    ("transforms", "transforms", "failed_transforms", "Failed transforms", "transform(s) failed: they stop updating their destination index"),
    ("ml", "ml_jobs", "failed_ml_jobs", "Failed ML jobs", "anomaly detection job(s) failed: no results until reset"),
    ("ccr", "ccr_stats", "failed_followers", "Failed CCR followers", "follower index(es) stopped following on an error"),
)


def job_checks(jobs: Optional[Dict[str, Any]], errors: Dict[str, str]) -> List[Dict[str, Any]]:
    """Failed transforms, ML anomaly detection jobs and CCR followers (a feature the license does not include has
    no check)."""
    checks: List[Dict[str, Any]] = []
    for section, part, id_, title, effect in JOB_CHECKS:
        if jobs is None:
            checks.append(_unknown(id_, "jobs", title, "warning", f"Jobs not available: {errors.get('jobs', 'not collected yet')}"))
            continue
        if section in (jobs.get("unlicensed") or []):
            continue
        items = jobs.get(section)
        if items is None:
            checks.append(_unknown(id_, "jobs", title, "warning",
                                   f"Not available: {(jobs.get('errors') or {}).get(part, 'not collected')}"))
            continue
        failed = [x for x in items if x.get("failed")]
        checks.append(_check(
            id_, "jobs", title, "warning", bool(failed),
            f"{len(failed)} {effect}" if failed else f"No failed {title.split(' ', 1)[1].lower()}", "state failed", [],
            [f"{x['id']}: {x.get('reason') or 'no reason given'}" for x in failed], link="jobs"))
    return checks


def health_report_checks(report: Optional[Dict[str, Any]], errors: Dict[str, str]) -> List[Dict[str, Any]]:
    if report is None:
        return [_unknown("es_health_report", "es", "Elasticsearch health report", "info",
                         f"Health report not available: {errors.get('health_report', 'not collected yet')}")]
    checks = []
    for name, ind in sorted((report.get("indicators") or {}).items()):
        status = ind.get("status") or "unknown"
        impacts = [i.get("description") for i in ind.get("impacts") or [] if i.get("description")]
        checks.append(_check(
            f"es_{name}", "es", name.replace("_", " ").capitalize(), HEALTH_SEVERITY.get(status, "info"),
            status != "green", ind.get("symptom") or status, f"indicator {status}", [], impacts))
    return checks


def evaluate(nodes: Optional[Dict[str, Any]], health: Optional[Dict[str, Any]], shards: Optional[Dict[str, Any]],
             advisor: Optional[Dict[str, Any]], errors: Optional[Dict[str, str]] = None,
             snapshots: Optional[Dict[str, Any]] = None, now_ms: Optional[int] = None,
             indices: Optional[Dict[str, Any]] = None, jobs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """All checks (failed ones first by severity), counts of failed checks per severity, the health report
    status, the certificates and license. A sample that is missing makes its checks "unknown"."""
    advisor = advisor or {}
    errors = {**(advisor.get("errors") or {}), **(errors or {})}
    now_ms = now_ms if now_ms is not None else round(time.time() * 1000)
    certificates = summarize_certificates(advisor["certificates"], now_ms) if advisor.get("certificates") is not None else None
    license_ = summarize_license(advisor.get("license"), now_ms)
    node_list = (nodes or {}).get("nodes") or []
    checks: List[Dict[str, Any]] = []
    if nodes is None:
        why = f"Node stats not available: {errors.get('nodes', 'not collected yet')}"
        checks.append(_unknown("nodes", "node", "Node checks", "warning", why))
    else:
        checks += node_checks(node_list)
    checks += disk_checks(node_list, health, shards, advisor.get("settings"), advisor.get("ilm"), errors, indices, now_ms)
    checks += master_checks(node_list, advisor.get("settings"), advisor.get("voting"), errors) if nodes is not None else []
    checks += load_checks(node_list, health) if nodes is not None else []
    checks += security_checks(certificates, license_, errors)
    checks += snapshot_checks(snapshots, errors, now_ms)
    checks += job_checks(jobs, errors)
    checks += template_checks(advisor.get("legacy_templates"), errors)
    checks += health_report_checks(advisor.get("health_report"), errors)
    order = {"fail": 0, "unknown": 1, "pass": 2}
    checks.sort(key=lambda x: (order[x["status"]], SEVERITY_ORDER[x["severity"]], list(CATEGORIES).index(x["category"])))
    failed = [x for x in checks if x["status"] == "fail"]
    report = advisor.get("health_report")
    return {
        "checks": checks,
        "counts": {sev: sum(1 for x in failed if x["severity"] == sev) for sev in SEVERITY_ORDER},
        "failed": len(failed),
        "unknown": sum(1 for x in checks if x["status"] == "unknown"),
        "total": len(checks),
        "categories": CATEGORIES,
        "health_report_status": report.get("status") if report else None,
        "certificates": certificates,
        "license": license_,
        "errors": errors,
    }


def summarize_health_details(reports: Dict[str, Any]) -> Dict[str, Any]:
    """Verbose health report of the indicators that are not green: symptom, impacts, diagnosis (cause,
    action, docs link, affected resources) per indicator; a failed indicator as its error."""
    result = {}
    for name, body in reports.items():
        if isinstance(body, Exception):
            result[name] = {"error": str(body) or type(body).__name__}
            continue
        ind = (body.get("indicators") or {}).get(name) or {}
        result[name] = {
            "status": ind.get("status"),
            "symptom": ind.get("symptom"),
            "details": ind.get("details"),
            "impacts": [{"severity": i.get("severity"), "description": i.get("description"),
                         "areas": i.get("impact_areas")} for i in ind.get("impacts") or []],
            "diagnosis": [{
                "cause": d.get("cause"), "action": d.get("action"), "help_url": d.get("help_url"),
                "resources": [{"type": r.get("type"),
                               "items": [x if isinstance(x, str) else (x.get("name") or x.get("node_id") or str(x))
                                         for x in (r.get("indices") or r.get("nodes") or r.get("slm_policies")
                                                   or r.get("ilm_policies") or r.get("feature_states") or [])][:MAX_ITEMS]}
                              for r in d.get("affected_resources") or []]
                if isinstance(d.get("affected_resources"), list) else
                [{"type": k, "items": [x if isinstance(x, str) else (x.get("name") or x.get("node_id") or str(x))
                                       for x in v][:MAX_ITEMS]}
                 for k, v in (d.get("affected_resources") or {}).items() if isinstance(v, list)],
            } for d in ind.get("diagnosis") or []],
        }
    return result
