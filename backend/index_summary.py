# Indices page: index list with data streams, indexing / search rates per index, filtering / grouping per
# request, and the detail of one index (on demand).

from typing import Any, Dict, List, Optional

HEALTH_ORDER = {"red": 0, "yellow": 1, "green": 2}
SORT_KEYS = {"size": "store", "docs": "docs", "index_rate": "index_rate", "search_rate": "search_rate"}
# Settings shown on top in the detail panel (all settings are listed below them)
DEFAULT_TOTAL_FIELDS_LIMIT = 1000
KEY_SETTINGS = [
    "index.number_of_shards", "index.number_of_replicas", "index.auto_expand_replicas", "index.refresh_interval",
    "index.lifecycle.name", "index.lifecycle.rollover_alias", "index.routing.allocation.include._tier_preference",
    "index.codec", "index.mode", "index.hidden", "index.priority", "index.translog.durability",
    "index.mapping.total_fields.limit", "index.blocks.read_only", "index.blocks.read_only_allow_delete",
    "index.blocks.write", "index.creation_date", "index.version.created",
]
# ILM explain fields shown in the detail panel
ILM_FIELDS = ["managed", "policy", "phase", "action", "step", "age", "failed_step", "step_info", "is_auto_retryable_error",
              "failed_step_retry_count", "phase_time_millis", "action_time_millis", "step_time_millis"]


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def summarize_indices(cat: List[Dict[str, Any]], data_streams: Dict[str, Any]) -> Dict[str, Any]:
    """Indices with their data stream (write index = last backing index), counts per health / status.
    `system`: hidden or system index (name starting with a dot), except the backing indices of a data stream
    that is not hidden / system."""
    streams: Dict[str, Dict[str, Any]] = {}
    member: Dict[str, str] = {}
    for ds in data_streams.get("data_streams") or []:
        names = [i.get("index_name") for i in ds.get("indices") or [] if i.get("index_name")]
        streams[ds["name"]] = {
            "name": ds["name"],
            "write_index": names[-1] if names else None,
            "hidden": bool(ds.get("hidden")),
            "system": bool(ds.get("system")),
            "status": (ds.get("status") or "").lower() or None,
            "template": ds.get("template"),
            "ilm_policy": ds.get("ilm_policy"),
            "generation": ds.get("generation"),
        }
        for name in names:
            member[name] = ds["name"]

    indices = []
    for c in cat:
        name = c.get("index") or ""
        stream = streams.get(member.get(name, ""))
        indices.append({
            "index": name,
            "health": c.get("health"),
            "status": c.get("status"),
            "pri": _int(c.get("pri")),
            "rep": _int(c.get("rep")),
            "docs": _int(c.get("docs.count")),
            "docs_deleted": _int(c.get("docs.deleted")),
            "store": _int(c.get("store.size")),
            "pri_store": _int(c.get("pri.store.size")),
            "created": _int(c.get("creation.date")),
            "data_stream": stream["name"] if stream else None,
            "is_write": bool(stream and stream["write_index"] == name),
            "system": (stream["hidden"] or stream["system"]) if stream else name.startswith("."),
        })
    count = lambda key: {v: sum(1 for i in indices if i[key] == v) for v in sorted({i[key] for i in indices if i[key]})}  # noqa: E731
    return {
        "total": len(indices),
        "health": count("health"),
        "status": count("status"),
        "data_streams": len(streams),
        "system": sum(1 for i in indices if i["system"]),
        "store": sum(i["store"] or 0 for i in indices),
        "docs": sum(i["docs"] or 0 for i in indices),
        "indices": indices,
        "streams": streams,
    }


def summarize_index_stats(stats: Dict[str, Any], ts: float, prev: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Indexing docs/s (primaries) and search queries/s (all copies) per index since the previous sample.
    Returns {"rates": {index: {...}}, "counters": ...} (counters are kept by the collector)."""
    counters: Dict[str, Any] = {"ts": ts, "indices": {}}
    rates: Dict[str, Dict[str, Optional[float]]] = {}
    old = (prev or {}).get("indices", {})
    dt = ts - prev["ts"] if prev else 0
    for name, s in (stats.get("indices") or {}).items():
        cur = {
            "index": ((s.get("primaries") or {}).get("indexing") or {}).get("index_total"),
            "search": ((s.get("total") or {}).get("search") or {}).get("query_total"),
        }
        counters["indices"][name] = cur
        before = old.get(name)

        def rate(key: str) -> Optional[float]:
            if not before or dt <= 0 or cur[key] is None or before[key] is None or cur[key] < before[key]:
                return None  # first sample, new index or counters reset (node restart, shard moved)
            return round((cur[key] - before[key]) / dt, 2)
        rates[name] = {"index_rate": rate("index"), "search_rate": rate("search")}
    return {"rates": rates, "counters": counters}


def _worst(values: List[Optional[str]]) -> Optional[str]:
    known = [v for v in values if v in HEALTH_ORDER]
    return min(known, key=lambda v: HEALTH_ORDER[v]) if known else None


def _sum(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
    values = [r[key] for r in rows if r.get(key) is not None]
    return round(sum(values), 2) if values else None


def index_list(summary: Dict[str, Any], rates: Optional[Dict[str, Dict[str, Any]]], limit: int, search: str = "",
               health: str = "", hide_system: bool = True, write_only: bool = False, view: str = "flat",
               sort: str = "size") -> Dict[str, Any]:
    """Indices matching the filters, the first `limit` by `sort` (descending).
    view "flat": one row per index; "streams": data streams as rows with their backing indices in `children`
    (newest first, totals over the matching ones), other indices as their own rows.
    search: index or data stream name contains it (case insensitive); write_only: only the write index of
    each data stream (other indices stay)."""
    search = search.strip().lower()
    rows = []
    for i in summary["indices"]:
        if hide_system and i["system"]:
            continue
        if health and i["health"] != health:
            continue
        if write_only and i["data_stream"] and not i["is_write"]:
            continue
        if search and search not in i["index"].lower() and search not in (i["data_stream"] or "").lower():
            continue
        row = {**i, "kind": "index"}
        if rates is not None:
            r = rates.get(i["index"]) or {}
            row["index_rate"], row["search_rate"] = r.get("index_rate"), r.get("search_rate")
        rows.append(row)

    if view == "streams":
        groups: Dict[str, List[Dict[str, Any]]] = {}
        result = []
        for r in rows:
            if r["data_stream"]:
                groups.setdefault(r["data_stream"], []).append(r)
            else:
                result.append(r)
        for name, children in groups.items():
            ds = summary["streams"][name]
            children.sort(key=lambda c: c.get("created") or 0, reverse=True)
            result.append({
                "kind": "stream",
                "index": name,
                "data_stream": name,
                "health": _worst([c["health"] for c in children]),
                "status": None,
                "backing": len(children),
                "write_index": ds["write_index"],
                "ilm_policy": ds["ilm_policy"],
                "template": ds["template"],
                "docs": _sum(children, "docs"),
                "store": _sum(children, "store"),
                "pri_store": _sum(children, "pri_store"),
                "index_rate": _sum(children, "index_rate"),
                "search_rate": _sum(children, "search_rate"),
                "created": max((c.get("created") or 0 for c in children), default=None),
                "system": ds["hidden"] or ds["system"],
                "children": children,
            })
        rows = result

    key = SORT_KEYS.get(sort, "store")
    rows.sort(key=lambda r: r.get(key) if r.get(key) is not None else -1, reverse=True)
    return {
        "total": summary["total"], "health": summary["health"], "status": summary["status"],
        "data_streams": summary["data_streams"], "system": summary["system"],
        "store": summary["store"], "docs": summary["docs"],
        "matching": len(rows), "limit": limit, "rows": rows[:limit], "rates": rates is not None,
    }


def _one(response: Dict[str, Any], index: str) -> Dict[str, Any]:
    """The entry of `index` in a per-index answer (a data stream name answers with its backing indices)."""
    return response.get(index) or next(iter(response.values()), {}) if response else {}


def count_fields(properties: Dict[str, Any]) -> int:
    """Mapped fields as index.mapping.total_fields.limit counts them: fields, objects and multi-fields."""
    total = 0
    for field in (properties or {}).values():
        total += 1 + count_fields(field.get("properties") or {}) + count_fields(field.get("fields") or {})
    return total


def field_usage(mapping: Dict[str, Any], flat: Dict[str, Any]) -> Dict[str, Any]:
    """Field count (plus runtime fields) against index.mapping.total_fields.limit (default when not set)."""
    mappings = mapping.get("mappings") or {}
    count = count_fields(mappings.get("properties") or {}) + len(mappings.get("runtime") or {})
    try:
        limit = int(flat.get("index.mapping.total_fields.limit", DEFAULT_TOTAL_FIELDS_LIMIT))
    except (TypeError, ValueError):
        limit = DEFAULT_TOTAL_FIELDS_LIMIT
    return {"count": count, "limit": limit, "percent": round(count / limit * 100, 1) if limit > 0 else None}


def index_detail(raw: Dict[str, Any], index: str, summary: Optional[Dict[str, Any]],
                 shards: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Detail panel of one index: list row, data stream, key / all settings, aliases, ILM explain, shards, field
    count. A part that could not be fetched is empty, its error in `errors`."""
    errors = {part: raw[part]["error"] for part in ("settings", "aliases", "ilm", "mapping")
              if "error" in (raw.get(part) or {})}
    flat = {} if "settings" in errors else _one(raw["settings"], index).get("settings", {})
    aliases = [] if "aliases" in errors else [
        {"name": name, **{k: v for k, v in (a or {}).items() if k in ("is_write_index", "is_hidden", "filter", "routing")}}
        for name, a in (_one(raw["aliases"], index).get("aliases") or {}).items()]
    ilm = {} if "ilm" in errors else {
        k: v for k, v in ((raw["ilm"].get("indices") or {}).get(index) or {}).items() if k in ILM_FIELDS}
    row = next((i for i in (summary or {}).get("indices", []) if i["index"] == index), None)
    stream = (summary or {}).get("streams", {}).get(row["data_stream"]) if row and row["data_stream"] else None
    index_shards = sorted((s for s in (shards or {}).get("all", []) if s.get("index") == index),
                          key=lambda s: (s.get("shard") or 0, s.get("prirep") != "p"))
    return {
        "index": index,
        "row": row,
        "data_stream": stream,
        "key_settings": {k: flat[k] for k in KEY_SETTINGS if k in flat},
        "settings": flat,
        "aliases": aliases,
        "ilm": ilm,
        "shards": index_shards,
        "fields": None if "mapping" in errors or "mapping" not in raw else field_usage(_one(raw["mapping"], index), flat),
        "errors": errors,
    }
