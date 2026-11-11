# Collector: fetches cluster data on behalf of the UI, one shared sample per cluster, data type and interval.
#
# The UI drives it: a data type is fetched only when someone asks for it and the cached sample is older than
# its interval (per cluster and data type, see poll_store.py). Nobody looking = no polling (a hidden browser
# tab does not poll). Requests arriving together share one fetch; errors are cached for the interval too,
# so an unreachable cluster is not hammered by several viewers. Rates come from the previous nodes sample.

import asyncio
import logging
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import node_summary
import perf_stats
import pressure_summary
from elastic_cluster import ElasticCluster

logger = logging.getLogger(__name__)

# Single attempt per fetch (no retries), at most this many seconds
FETCH_TIMEOUT = 10
# A sample counts as fresh until this part of the interval is over (UI timers are not exact)
FRESH_RATIO = 0.9
# Manual refresh: refetch unless the sample is younger than this
FORCE_MIN_AGE = 5.0
# Tasks: descriptions cut after this many characters, children listed per top-level task
MAX_DESCRIPTION = 2000
MAX_CHILDREN = 100
# Hot threads (on demand): sampling time per thread, and at most one capture per node within FORCE_MIN_AGE
HOT_THREADS_INTERVAL = "500ms"


@dataclass
class Sample:
    data: Any = None
    error: Optional[str] = None
    collected_at: float = 0.0   # wall clock (epoch seconds), shown in the UI
    monotonic: float = 0.0      # age calculation


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def summarize_shards(shards: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts per state and per node, every shard that is not STARTED, and the shards of each node
    (`by_node`, node name -> shards; served per node only, see node_shards)."""
    per_node: Dict[str, Counter] = {}
    by_node: Dict[str, List[Dict[str, Any]]] = {}
    for s in shards:
        s["docs"], s["store"] = _int(s.get("docs")), _int(s.get("store"))
        if s.get("node"):
            per_node.setdefault(s["node"], Counter())[s.get("state")] += 1
            by_node.setdefault(s["node"], []).append(s)
    return {
        "total": len(shards),
        "states": dict(Counter(s.get("state") for s in shards)),
        "per_node": {node: dict(c) for node, c in sorted(per_node.items())},
        "not_started": [s for s in shards if s.get("state") != "STARTED"],
        "by_node": by_node,
    }


def node_shards(summary: Dict[str, Any], node: str) -> Dict[str, Any]:
    """Shards of one node (name), largest first. A relocating shard is listed on its source node."""
    shards = sorted(summary["by_node"].get(node, []), key=lambda s: s.get("store") or 0, reverse=True)
    return {
        "node": node,
        "total": len(shards),
        "states": summary["per_node"].get(node, {}),
        "primaries": sum(1 for s in shards if s.get("prirep") == "p"),
        "docs": sum(s.get("docs") or 0 for s in shards),
        "store": sum(s.get("store") or 0 for s in shards),
        "shards": shards,
    }


def summarize_tasks(tasks: Dict[str, Any]) -> Dict[str, Any]:
    """Top-level tasks (no parent, or the parent is gone) with their descendants, longest running first,
    plus counts of top-level tasks per action and node. The limit / filters are applied per request (task_list)."""
    flat: Dict[str, Dict[str, Any]] = {}
    for node_id, node in (tasks.get("nodes") or {}).items():
        for task_id, t in (node.get("tasks") or {}).items():
            description = t.get("description") or ""
            flat[task_id] = {
                "id": task_id,
                "node": node_id,
                "node_name": node.get("name") or node_id,
                "action": t.get("action"),
                "description": description[:MAX_DESCRIPTION] + ("..." if len(description) > MAX_DESCRIPTION else ""),
                "running_time_ms": round((t.get("running_time_in_nanos") or 0) / 1_000_000),
                "start_time": t.get("start_time_in_millis"),
                "cancellable": t.get("cancellable"),
                "cancelled": t.get("cancelled"),
                "parent_task_id": t.get("parent_task_id"),
            }

    def root_of(task: Dict[str, Any]) -> Dict[str, Any]:
        seen = set()
        while task.get("parent_task_id") in flat and task["id"] not in seen:
            seen.add(task["id"])
            task = flat[task["parent_task_id"]]
        return task

    roots: Dict[str, Dict[str, Any]] = {}
    children: Dict[str, List[Dict[str, Any]]] = {}
    for t in flat.values():
        root = root_of(t)
        if root is t:
            roots[t["id"]] = t
        else:
            children.setdefault(root["id"], []).append(t)

    top = []
    for root_id, root in roots.items():
        kids = sorted(children.get(root_id, []), key=lambda t: t["running_time_ms"], reverse=True)
        top.append({**root, "child_count": len(kids), "children": kids[:MAX_CHILDREN]})
    top.sort(key=lambda t: t["running_time_ms"], reverse=True)
    return {
        "total": len(flat),
        "top_level": len(top),
        "actions": dict(Counter(t["action"] for t in top).most_common()),
        "per_node": dict(Counter(t["node_name"] for t in top).most_common()),
        "tasks": top,
    }


def is_persistent(action: str) -> bool:
    """Persistent tasks run all the time (ML jobs / datafeeds, transforms, CCR, geoip downloader, health node...):
    their actions end with "[c]"."""
    return (action or "").endswith("[c]")


def task_list(summary: Dict[str, Any], limit: int, include: Optional[List[str]] = None,
              exclude: Optional[List[str]] = None, node: Optional[str] = None,
              hide_persistent: bool = False) -> Dict[str, Any]:
    """The `limit` longest running top-level tasks matching the filters: actions in `include` (all when empty),
    not in `exclude`, on node (name), without persistent tasks."""
    include_set, exclude_set = set(include or []), set(exclude or [])
    matching = [t for t in summary["tasks"]
                if (not include_set or t["action"] in include_set) and t["action"] not in exclude_set
                and (not node or t["node_name"] == node) and not (hide_persistent and is_persistent(t["action"]))]
    persistent = sum(1 for t in summary["tasks"] if is_persistent(t["action"]))
    return {**{k: v for k, v in summary.items() if k != "tasks"},
            "persistent": persistent, "matching": len(matching), "limit": limit, "tasks": matching[:limit]}


class ClusterCollector:

    def __init__(self, cluster: ElasticCluster, intervals: Callable[[], Dict[str, int]]):
        self.cluster = cluster
        self._intervals = intervals
        self._samples: Dict[str, Sample] = {}
        self._inflight: Dict[str, asyncio.Task] = {}
        # nodes: static info per node (refetched when the node set changes) and counters of the previous sample
        self._node_info: Dict[str, Dict[str, Any]] = {}
        self._prev_counters: Optional[Dict[str, Dict[str, Any]]] = None
        # performance: counters of the previous sample and the history (default 2 hours)
        self._perf_counters: Optional[Dict[str, Dict[str, Any]]] = None
        self.perf_history = perf_stats.PerfHistory()
        self._pressure_counters: Optional[Dict[str, Dict[str, Any]]] = None
        self._hot_threads: Dict[Tuple[str, int], Sample] = {}
        self._hot_inflight: Dict[Tuple[str, int], asyncio.Task] = {}
        self._fetchers: Dict[str, Callable[[], Awaitable[Any]]] = {
            "nodes": self._fetch_nodes,
            "pressure": self._fetch_pressure,
            "performance": self._fetch_performance,
            "health": lambda: self.cluster.health(timeout=FETCH_TIMEOUT),
            "shards": self._fetch_shards,
            "tasks": self._fetch_tasks,
            "settings": lambda: self.cluster.get_cluster_settings(timeout=FETCH_TIMEOUT),
        }

    def interval(self, data_type: str) -> int:
        return self._intervals()[data_type]

    async def get(self, data_type: str, force: bool = False) -> Sample:
        """Cached sample if still fresh, otherwise a new one (shared with concurrent requests)."""
        sample = self._samples.get(data_type)
        if sample:
            interval = self.interval(data_type)
            max_age = FORCE_MIN_AGE if force else (interval * FRESH_RATIO if interval else float("inf"))
            if time.monotonic() - sample.monotonic < max_age:
                return sample

        task = self._inflight.get(data_type)
        if not task:
            task = asyncio.create_task(self._collect(data_type))
            self._inflight[data_type] = task
            task.add_done_callback(lambda _: self._inflight.pop(data_type, None))
        # shield: a viewer closing the request does not cancel the fetch for the others
        return await asyncio.shield(task)

    async def hot_threads(self, node_id: str, threads: int) -> Sample:
        """Hot threads of one node, on demand (not polled). Several viewers within FORCE_MIN_AGE share one capture."""
        key = (node_id, threads)
        sample = self._hot_threads.get(key)
        if sample and time.monotonic() - sample.monotonic < FORCE_MIN_AGE:
            return sample
        task = self._hot_inflight.get(key)
        if not task:
            async def capture() -> Sample:
                try:
                    data, error = await self.cluster.get_hot_threads(
                        node_id, threads=threads, interval=HOT_THREADS_INTERVAL, timeout=FETCH_TIMEOUT), None
                except Exception as e:
                    data, error = None, str(e) or type(e).__name__
                result = Sample(data=data, error=error, collected_at=time.time(), monotonic=time.monotonic())
                self._hot_threads[key] = result
                return result
            task = asyncio.create_task(capture())
            self._hot_inflight[key] = task
            task.add_done_callback(lambda _: self._hot_inflight.pop(key, None))
        return await asyncio.shield(task)

    async def _collect(self, data_type: str) -> Sample:
        try:
            data, error = await self._fetchers[data_type](), None
        except Exception as e:
            data, error = None, str(e) or type(e).__name__
            logger.warning(f"Collecting {data_type} of {self.cluster.cluster_name or self.cluster.url} failed: {error}")
        sample = Sample(data=data, error=error, collected_at=time.time(), monotonic=time.monotonic())
        self._samples[data_type] = sample
        return sample

    async def _fetch_nodes(self) -> Dict[str, Any]:
        stats, master_id = await asyncio.gather(
            self.cluster.get_nodes_stats(
                metric=node_summary.NODES_STATS_METRICS, index_metric=node_summary.NODES_STATS_INDEX_METRICS,
                filter_path=node_summary.NODES_STATS_FILTER, timeout=FETCH_TIMEOUT),
            self.cluster.get_master_id(timeout=FETCH_TIMEOUT),
        )
        node_ids = set((stats.get("nodes") or {}).keys())
        if not node_ids <= self._node_info.keys():
            try:
                self._node_info = node_summary.parse_node_info(await self.cluster.get_nodes_info(
                    metric=node_summary.NODES_INFO_METRICS, filter_path=node_summary.NODES_INFO_FILTER,
                    timeout=FETCH_TIMEOUT))
            except Exception as e:
                logger.warning(f"Could not fetch node info of {self.cluster.cluster_name}: {e}")

        summary = node_summary.summarize(stats, master_id, self._node_info, self._prev_counters)
        self._prev_counters = summary.pop("counters")
        return summary

    async def _fetch_performance(self) -> Dict[str, Any]:
        stats = await self.cluster.get_nodes_stats(
            metric=perf_stats.PERF_STATS_METRICS, index_metric=perf_stats.PERF_STATS_INDEX_METRICS,
            filter_path=perf_stats.PERF_STATS_FILTER, timeout=FETCH_TIMEOUT)
        summary = perf_stats.summarize_perf(stats, self._perf_counters)
        self._perf_counters = summary.pop("counters")
        self.perf_history.add(time.time(), summary["nodes"])
        return summary

    async def _fetch_pressure(self) -> Dict[str, Any]:
        stats = await self.cluster.get_nodes_stats(
            metric=pressure_summary.PRESSURE_STATS_METRICS, filter_path=pressure_summary.PRESSURE_STATS_FILTER,
            timeout=FETCH_TIMEOUT)
        summary = pressure_summary.summarize_pressure(stats, self._pressure_counters)
        self._pressure_counters = summary.pop("counters")
        return summary

    async def _fetch_shards(self) -> Dict[str, Any]:
        return summarize_shards(await self.cluster.get_shards_list(timeout=FETCH_TIMEOUT))

    async def _fetch_tasks(self) -> Dict[str, Any]:
        return summarize_tasks(await self.cluster.get_tasks(timeout=FETCH_TIMEOUT))
