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
from typing import Any, Awaitable, Callable, Dict, List, Optional

import node_summary
from elastic_cluster import ElasticCluster

logger = logging.getLogger(__name__)

# Single attempt per fetch (no retries), at most this many seconds
FETCH_TIMEOUT = 10
# A sample counts as fresh until this part of the interval is over (UI timers are not exact)
FRESH_RATIO = 0.9
# Manual refresh: refetch unless the sample is younger than this
FORCE_MIN_AGE = 1.0
# Tasks: the longest running ones returned in full
TOP_TASKS = 100


@dataclass
class Sample:
    data: Any = None
    error: Optional[str] = None
    collected_at: float = 0.0   # wall clock (epoch seconds), shown in the UI
    monotonic: float = 0.0      # age calculation


def summarize_shards(shards: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts per state and per node, plus every shard that is not STARTED."""
    per_node: Dict[str, Counter] = {}
    for s in shards:
        if s.get("node"):
            per_node.setdefault(s["node"], Counter())[s.get("state")] += 1
    return {
        "total": len(shards),
        "states": dict(Counter(s.get("state") for s in shards)),
        "per_node": {node: dict(c) for node, c in sorted(per_node.items())},
        "not_started": [s for s in shards if s.get("state") != "STARTED"],
    }


def summarize_tasks(tasks: Dict[str, Any]) -> Dict[str, Any]:
    """Counts per action and per node, plus the TOP_TASKS longest running tasks."""
    flat = []
    raw = tasks.get("tasks") or []
    # group_by=none gives a list (with "node" + "id"); grouped responses give a dict keyed by task id
    items = raw.items() if isinstance(raw, dict) else ((f"{t.get('node')}:{t.get('id')}", t) for t in raw)
    for task_id, t in items:
        flat.append({
            "id": task_id,
            "node": t.get("node"),
            "action": t.get("action"),
            "running_time_ms": round((t.get("running_time_in_nanos") or 0) / 1_000_000),
            "cancellable": t.get("cancellable"),
            "parent_task_id": t.get("parent_task_id"),
        })
    flat.sort(key=lambda t: t["running_time_ms"], reverse=True)
    return {
        "total": len(flat),
        "actions": dict(Counter(t["action"] for t in flat).most_common()),
        "per_node": dict(Counter(t["node"] for t in flat).most_common()),
        "longest": flat[:TOP_TASKS],
    }


class ClusterCollector:

    def __init__(self, cluster: ElasticCluster, intervals: Callable[[], Dict[str, int]]):
        self.cluster = cluster
        self._intervals = intervals
        self._samples: Dict[str, Sample] = {}
        self._inflight: Dict[str, asyncio.Task] = {}
        # nodes: static info per node (refetched when the node set changes) and counters of the previous sample
        self._node_info: Dict[str, Dict[str, Any]] = {}
        self._prev_counters: Optional[Dict[str, Dict[str, Any]]] = None
        self._fetchers: Dict[str, Callable[[], Awaitable[Any]]] = {
            "nodes": self._fetch_nodes,
            "pressure": self._fetch_pressure,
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

    async def _fetch_pressure(self) -> Dict[str, Any]:
        return await self.cluster.get_nodes_stats(
            metric="indexing_pressure,jvm", timeout=FETCH_TIMEOUT,
            filter_path=["nodes.*.name", "nodes.*.ip", "nodes.*.roles", "nodes.*.indexing_pressure.memory",
                         "nodes.*.jvm.mem.heap_used_in_bytes", "nodes.*.jvm.mem.heap_max_in_bytes"])

    async def _fetch_shards(self) -> Dict[str, Any]:
        return summarize_shards(await self.cluster.get_shards_list(timeout=FETCH_TIMEOUT))

    async def _fetch_tasks(self) -> Dict[str, Any]:
        return summarize_tasks(await self.cluster.get_tasks(timeout=FETCH_TIMEOUT))
