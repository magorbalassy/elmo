# Settings that differ from the defaults, for the settings card of the health page:
# - cluster settings set through the API (persistent / transient), each with the value it falls back to
#   (`include_defaults`: the elasticsearch.yml value of the node that answered, else the built-in default)
# - node settings (_nodes/settings): only what was set explicitly (elasticsearch.yml, -E, the operator), grouped
#   per setting, with the values that differ between nodes. ES adds a few itself (ML node attributes, transport
#   types...): kept apart as "automatic".
# The defaults returned by _cluster/settings include the answering node's own elasticsearch.yml values, so node
# settings can not be compared with the built-in defaults.

from typing import Any, Dict, List, Optional

# Added by Elasticsearch itself, not by the user
AUTO_KEYS = {"cluster.election.strategy", "http.type", "http.type.default", "transport.type", "transport.type.default",
             "node.attr.xpack.installed", "path.home"}
AUTO_PREFIXES = ("node.attr.ml.", "node.attr.transform.")
# Different on every node by nature (names, addresses, node attributes): not highlighted when they differ
PER_NODE_KEYS = {"node.name", "network.host"}
PER_NODE_PREFIXES = ("node.attr.",)
PER_NODE_SUFFIXES = (".publish_host", ".bind_host", ".publish_port")
# Characters of a value kept
MAX_VALUE = 500
# Node names listed per value
MAX_NODES = 20


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, list):
        text = ", ".join(str(v) for v in value) if value else "[]"
    else:
        text = str(value)
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE] + "..."


def is_auto(key: str) -> bool:
    return key in AUTO_KEYS or key.startswith(AUTO_PREFIXES)


def is_per_node(key: str) -> bool:
    return key in PER_NODE_KEYS or key.startswith(PER_NODE_PREFIXES) or key.endswith(PER_NODE_SUFFIXES)


def api_settings(cluster: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Persistent / transient cluster settings by key, with the value they fall back to."""
    persistent, transient = cluster.get("persistent") or {}, cluster.get("transient") or {}
    defaults = cluster.get("defaults") or {}
    return [{"key": k, "persistent": _text(persistent.get(k)), "transient": _text(transient.get(k)),
             "default": _text(defaults.get(k))}
            for k in sorted(set(persistent) | set(transient))]


def node_settings(nodes: Dict[str, Any]) -> Dict[str, Any]:
    """Explicitly set node settings, one row per key: the value on all nodes, or the values with their nodes
    ("not set" = None). Rows differing between nodes (not expected to) first."""
    node_list = [(n.get("name") or node_id, n.get("settings") or {}) for node_id, n in ((nodes or {}).get("nodes") or {}).items()]
    keys = sorted({k for _, s in node_list for k in s})
    rows = []
    for key in keys:
        by_value: Dict[Optional[str], List[str]] = {}
        for name, s in node_list:
            by_value.setdefault(_text(s.get(key)), []).append(name)
        values = sorted(by_value.items(), key=lambda kv: -len(kv[1]))
        same = len(values) == 1
        rows.append({
            "key": key,
            "auto": is_auto(key),
            "per_node": is_per_node(key),
            "same": same,
            "value": values[0][0] if same else None,
            "values": [] if same else [{"value": v, "count": len(names), "nodes": sorted(names)[:MAX_NODES]} for v, names in values],
        })
    rows.sort(key=lambda r: (r["same"] or r["per_node"], r["key"]))
    return {
        "nodes_total": len(node_list),
        "node_settings": [r for r in rows if not r["auto"]],
        "auto_settings": [r for r in rows if r["auto"]],
    }


def summarize_settings(parts: Dict[str, Any]) -> Dict[str, Any]:
    """`parts`: "cluster" (_cluster/settings with defaults, flat) and "nodes" (_nodes/settings, flat); a part that
    failed (exception) is left out with its error, both failing fails the sample."""
    errors = {k: str(v) or type(v).__name__ for k, v in parts.items() if isinstance(v, Exception)}
    if len(errors) == len(parts):
        raise RuntimeError("; ".join(f"{k}: {v}" for k, v in errors.items()))
    cluster, nodes = parts.get("cluster"), parts.get("nodes")
    result: Dict[str, Any] = {"api": None, "nodes_total": None, "node_settings": None, "auto_settings": None, "errors": errors}
    if "cluster" not in errors:
        result["api"] = api_settings(cluster or {})
    if "nodes" not in errors:
        result.update(node_settings(nodes or {}))
    return result
