# Pending cluster tasks (_cluster/pending_tasks): cluster state changes waiting for the elected master, made
# compact for the pending tasks page: counts per priority and per kind of change, the longest waiting ones.

import re
from typing import Any, Dict, List

# Tasks listed (longest waiting first); a master falling behind can have thousands queued
MAX_TASKS = 500
# Characters of a task's source kept (mapping updates can carry long descriptions)
MAX_SOURCE = 1000
# Priorities in the master's order (highest first)
PRIORITIES = ("IMMEDIATE", "URGENT", "HIGH", "NORMAL", "LOW", "LANGUID")

_KIND = re.compile(r"^[^\s\[({]+")


def task_kind(source: str) -> str:
    """The kind of change: the source up to the first space or bracket, e.g. "create-index", "put-mapping",
    "shard-started", "cluster_reroute"."""
    match = _KIND.match(source or "")
    return match.group(0) if match else "(unknown)"


def summarize_pending(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Totals, counts per priority (all PRIORITIES, in order) and per kind (most first, with the longest wait),
    and the MAX_TASKS longest waiting tasks."""
    tasks: List[Dict[str, Any]] = []
    for t in (raw or {}).get("tasks") or []:
        source = str(t.get("source") or "")
        tasks.append({
            "insert_order": t.get("insert_order"),
            "priority": str(t.get("priority") or "").upper() or None,
            "kind": task_kind(source),
            "source": source if len(source) <= MAX_SOURCE else source[:MAX_SOURCE] + "...",
            "executing": bool(t.get("executing")),
            "time_in_queue_ms": t.get("time_in_queue_millis"),
        })
    tasks.sort(key=lambda t: t["time_in_queue_ms"] or 0, reverse=True)

    priorities = {p: 0 for p in PRIORITIES}
    kinds: Dict[str, Dict[str, Any]] = {}
    for t in tasks:
        if t["priority"]:
            priorities[t["priority"]] = priorities.get(t["priority"], 0) + 1
        k = kinds.setdefault(t["kind"], {"kind": t["kind"], "count": 0, "oldest_ms": 0})
        k["count"] += 1
        k["oldest_ms"] = max(k["oldest_ms"], t["time_in_queue_ms"] or 0)

    return {
        "total": len(tasks),
        "executing": sum(1 for t in tasks if t["executing"]),
        "oldest_ms": tasks[0]["time_in_queue_ms"] if tasks else None,
        "priorities": priorities,
        "kinds": sorted(kinds.values(), key=lambda k: (-k["count"], k["kind"])),
        "limit": MAX_TASKS,
        "tasks": tasks[:MAX_TASKS],
    }
