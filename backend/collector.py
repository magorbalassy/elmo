# Collector: polls cluster data in the background, one shared sample per cluster and data type.
#
# Each data type is fetched at its interval while background polling is on for the cluster and the type
# (see poll_store.py); the UI only reads the cached samples (read), a manual refresh fetches at once.
# A type that is off is fetched only on manual refresh. Requests arriving together share one fetch; errors
# are cached too, and after a failure the wait doubles (backoff, at most BACKOFF_MAX), so an unreachable
# cluster is asked less and less often.
# Rates come from the previous sample.

import asyncio
import logging
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import advisor
import ilm_summary
import index_summary
import ingest_stats
import jobs_summary
import node_summary
import pending_summary
import perf_stats
import pressure_summary
import settings_summary
import snapshot_summary
from gather import gather_parts
from poll_store import auto_interval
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
# Shards: at most this many not started shards listed (the counts cover all)
MAX_PROBLEMS = 1000
# Advisor: voting exclusions (cluster state metadata, large on big clusters) at most every this many seconds
VOTING_INTERVAL = 600
# Background loop: checks every this many seconds which data types are due
POLL_TICK = 1.0
# After failed fetches the wait doubles per consecutive failure (from the interval), at most this many seconds
BACKOFF_MAX = 300
# The UI reads again this many seconds after the next sample is expected (at least MIN_NEXT_IN),
# and every OFF_READ_INTERVAL seconds while the data type is not polled
NEXT_IN_MARGIN = 0.5
MIN_NEXT_IN = 2.0
OFF_READ_INTERVAL = 30


@dataclass
class Sample:
    data: Any = None
    error: Optional[str] = None
    collected_at: float = 0.0   # wall clock (epoch seconds), shown in the UI
    monotonic: float = 0.0      # age calculation
    started: float = 0.0        # monotonic start of the fetch (background schedule)
    duration: Optional[float] = None  # seconds the fetch took


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _problem_order(s: Dict[str, Any]) -> Tuple[int, int, str, int]:
    """Unassigned primaries first, then unassigned replicas, initializing, relocating; longest unassigned first."""
    rank = {"UNASSIGNED": 0, "INITIALIZING": 2, "RELOCATING": 3}.get(s.get("state") or "", 4)
    if rank == 0 and s.get("prirep") != "p":
        rank = 1
    return rank, -(s.get("unassigned_for") or 0), s.get("index") or "", s.get("shard") or 0


def summarize_shards(shards: List[Dict[str, Any]], recoveries: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Counts per state, node and unassigned reason, the shards that are not STARTED (`problems`, at most
    MAX_PROBLEMS), active recoveries, all shards largest first (`all`, see shard_list) and the shards of each
    node (`by_node`, node name -> shards, see node_shards). `all` and `by_node` are not served as they are.
    A relocating shard counts on its source node, `relocating_to` is the target node."""
    per_node: Dict[str, Counter] = {}
    by_node: Dict[str, List[Dict[str, Any]]] = {}
    for s in shards:
        s["shard"] = _int(s.get("shard"))
        s["docs"], s["store"] = _int(s.get("docs")), _int(s.get("store"))
        s["unassigned_for"] = _ms(s.pop("unassigned.for", None))
        s["unassigned_reason"] = s.pop("unassigned.reason", None)
        details = s.pop("unassigned.details", None) or None
        s["unassigned_details"] = details[:MAX_DESCRIPTION] if details else None
        # RELOCATING: "source -> target_ip target_id target_name"
        node = s.get("node") or None
        if node and " -> " in node:
            node, target = node.split(" -> ", 1)
            s["relocating_to"] = target.split()[-1] if target.split() else None
        s["node"] = node
        if node:
            per_node.setdefault(node, Counter())[s.get("state")] += 1
            by_node.setdefault(node, []).append(s)
    unassigned = [s for s in shards if s.get("state") == "UNASSIGNED"]
    problems = sorted((s for s in shards if s.get("state") != "STARTED"), key=_problem_order)
    return {
        "total": len(shards),
        "primaries": sum(1 for s in shards if s.get("prirep") == "p"),
        "states": dict(Counter(s.get("state") for s in shards)),
        "unassigned_primaries": sum(1 for s in unassigned if s.get("prirep") == "p"),
        "unassigned_reasons": dict(Counter(s.get("unassigned_reason") or "unknown" for s in unassigned).most_common()),
        "per_node": {node: dict(c) for node, c in sorted(per_node.items())},
        "problems_total": len(problems),
        "problems": problems[:MAX_PROBLEMS],
        "recoveries": summarize_recoveries(recoveries or []),
        "all": sorted(shards, key=lambda s: s.get("store") or 0, reverse=True),
        "by_node": by_node,
    }


def _ms(value: Any) -> Optional[int]:
    """Duration from _cat with time=ms ("1234" or "1234ms")."""
    if isinstance(value, str) and value.endswith("ms"):
        value = value[:-2]
    try:
        return round(float(value))
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> Optional[float]:
    """Percentages from _cat ("45.2%")."""
    try:
        return float(str(value).rstrip("%"))
    except (TypeError, ValueError):
        return None


def summarize_recoveries(recoveries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Active recoveries, longest running first, with the average speed (recovered bytes / elapsed time)."""
    result = []
    for r in recoveries:
        ms, recovered = _ms(r.get("time")), _int(r.get("bytes_recovered"))
        result.append({
            "index": r.get("index"),
            "shard": _int(r.get("shard")),
            "type": r.get("type"),
            "stage": r.get("stage"),
            "source_node": r.get("source_node") if r.get("source_node") not in (None, "n/a") else None,
            "target_node": r.get("target_node"),
            "time_ms": ms,
            "files_percent": _float(r.get("files_percent")),
            "bytes_percent": _float(r.get("bytes_percent")),
            "bytes_total": _int(r.get("bytes_total")),
            "bytes_recovered": recovered,
            "translog_percent": _float(r.get("translog_ops_percent")),
            "bytes_per_sec": round(recovered * 1000 / ms) if ms and recovered is not None else None,
        })
    return sorted(result, key=lambda r: r["time_ms"] or 0, reverse=True)


def shard_list(summary: Dict[str, Any], limit: int, search: str = "", state: str = "", node: str = "") -> Dict[str, Any]:
    """The largest `limit` shards matching: index or node name contains `search` (case insensitive),
    `state`, `node` (name, also the target of a relocation)."""
    search = search.strip().lower()
    matching = [
        s for s in summary["all"]
        if (not state or s.get("state") == state)
        and (not node or node in (s.get("node"), s.get("relocating_to")))
        and (not search or search in (s.get("index") or "").lower() or search in (s.get("node") or "").lower())
    ]
    return {"total": summary["total"], "matching": len(matching), "limit": limit, "shards": matching[:limit],
            "nodes": list(summary["per_node"].keys())}


def split_hot_threads(text: str) -> List[Dict[str, Any]]:
    """Hot threads text of several nodes, one entry per node: name, id, its text and whether any thread was busy
    (anything after the "Hot threads at" line). Each node starts with `::: {name}{id}{...}`."""
    result = []
    for part in ("\n" + (text or "")).split("\n::: ")[1:]:
        header, _, body = part.partition("\n")
        fields = header.strip("{}").split("}{")
        lines = [ln for ln in body.splitlines() if ln.strip()]
        result.append({"name": fields[0], "id": fields[1] if len(fields) > 1 else "",
                       "text": "::: " + part.rstrip(), "busy": len(lines) > 1})
    return result


def summarize_explain(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Allocation explain made readable for many nodes: nodes with the same decision and the same deciders
    saying NO / THROTTLE are grouped, the biggest group first. Explanations often name node specific values
    (disk usage, shard copy), so each decider lists its distinct explanations with their nodes. `raw` is the
    full answer."""
    groups: Dict[Any, Dict[str, Any]] = {}
    for n in raw.get("node_allocation_decisions") or []:
        name = n.get("node_name") or n.get("node_id")
        deciders = sorted((d for d in n.get("deciders") or [] if d.get("decision") != "YES"),
                          key=lambda d: d.get("decider") or "")
        key = (n.get("node_decision"), tuple((d.get("decider"), d.get("decision")) for d in deciders))
        group = groups.setdefault(key, {
            "decision": n.get("node_decision"),
            "reasons": [{"decider": d.get("decider"), "decision": d.get("decision"), "explanations": {}}
                        for d in deciders],
            "nodes": [],
        })
        group["nodes"].append(name)
        for reason, d in zip(group["reasons"], deciders):
            reason["explanations"].setdefault(d.get("explanation") or "", []).append(name)
    for group in groups.values():
        for reason in group["reasons"]:
            reason["explanations"] = [{"text": t, "nodes": nodes} for t, nodes in
                                      sorted(reason["explanations"].items(), key=lambda e: len(e[1]), reverse=True)]
    can_remain = raw.get("can_remain_decisions") or []
    return {
        "index": raw.get("index"),
        "shard": raw.get("shard"),
        "primary": raw.get("primary"),
        "current_state": raw.get("current_state"),
        "current_node": (raw.get("current_node") or {}).get("name"),
        "unassigned_info": raw.get("unassigned_info"),
        "can_allocate": raw.get("can_allocate"),
        "allocate_explanation": raw.get("allocate_explanation"),
        "can_remain_on_current_node": raw.get("can_remain_on_current_node"),
        "can_remain_reasons": [d for d in can_remain if d.get("decision") != "YES"],
        "can_rebalance_cluster": raw.get("can_rebalance_cluster"),
        "can_rebalance_to_other_node": raw.get("can_rebalance_to_other_node"),
        "rebalance_explanation": raw.get("rebalance_explanation"),
        "node_groups": sorted(groups.values(), key=lambda g: len(g["nodes"]), reverse=True),
        "raw": raw,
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

    def __init__(self, cluster: ElasticCluster, intervals: Callable[[], Dict[str, Optional[int]]],
                 polled: Callable[[str], bool] = lambda _: False, history_store: Any = None, cluster_uuid: str = ""):
        self.cluster = cluster
        # performance history on disk (history_store.HistoryStore; None = memory only)
        self.history_store = history_store
        self.cluster_uuid = cluster_uuid
        self._intervals = intervals
        # data type -> polled in the background (cluster and type on)
        self.polled = polled
        self._loop: Optional[asyncio.Task] = None
        # shard count from the last health / shards sample, for the auto intervals (None = not known yet)
        self.shard_count: Optional[int] = None
        self._samples: Dict[str, Sample] = {}
        self._inflight: Dict[str, asyncio.Task] = {}
        # consecutive failed fetches per data type (backoff)
        self._failures: Dict[str, int] = {}
        # nodes: static info per node (refetched when the node set changes) and counters of the previous sample
        self._node_info: Dict[str, Dict[str, Any]] = {}
        self._prev_counters: Optional[Dict[str, Dict[str, Any]]] = None
        # performance: counters of the previous sample and the history (default 2 hours)
        self._perf_counters: Optional[Dict[str, Dict[str, Any]]] = None
        self._primary_counters: Optional[Dict[str, Any]] = None
        self.perf_history = perf_stats.PerfHistory(store=history_store, cluster=cluster_uuid, kind="performance")
        self._pressure_counters: Optional[Dict[str, Dict[str, Any]]] = None
        self.pressure_history = perf_stats.PerfHistory(store=history_store, cluster=cluster_uuid, kind="pressure")
        self._index_counters: Optional[Dict[str, Any]] = None
        # ingest: counters of the previous sample and the history per pipeline (default 2 hours)
        self._ingest_counters: Optional[Dict[str, Dict[str, Any]]] = None
        self.ingest_history = perf_stats.PerfHistory(store=history_store, cluster=cluster_uuid, kind="ingest")
        # advisor: last voting exclusions (monotonic time, list or error)
        self._voting: Optional[Tuple[float, Any]] = None
        # on demand (hot threads, allocation explain): last result per kind, requests in flight
        self._on_demand_samples: Dict[Tuple[Any, ...], Sample] = {}
        self._on_demand_inflight: Dict[Tuple[Any, ...], asyncio.Task] = {}
        self._fetchers: Dict[str, Callable[[], Awaitable[Any]]] = {
            "nodes": self._fetch_nodes,
            "pressure": self._fetch_pressure,
            "performance": self._fetch_performance,
            "health": lambda: self.cluster.health(timeout=FETCH_TIMEOUT),
            "shards": self._fetch_shards,
            "tasks": self._fetch_tasks,
            "pending_tasks": self._fetch_pending_tasks,
            "indices": self._fetch_indices,
            "index_stats": self._fetch_index_stats,
            "settings": self._fetch_settings,
            "advisor": self._fetch_advisor,
            "ingest": self._fetch_ingest,
            "snapshots": self._fetch_snapshots,
            "jobs": self._fetch_jobs,
        }

    def interval(self, data_type: str) -> int:
        """Polling interval in seconds; auto (None stored) -> by shard count."""
        seconds = self._intervals()[data_type]
        return auto_interval(self.shard_count) if seconds is None else seconds

    def is_auto(self, data_type: str) -> bool:
        return self._intervals()[data_type] is None

    def start(self) -> None:
        """Start the background polling loop (once)."""
        if not self._loop:
            self._loop = asyncio.create_task(self._run())
            if self.history_store:
                self._preload = asyncio.create_task(self._preload_history())

    async def _preload_history(self) -> None:
        """Last 2 hours from the history store into the memory histories (restart, cluster edited)."""
        since = time.time() - perf_stats.HISTORY_SECONDS
        for history in (self.perf_history, self.pressure_history, self.ingest_history):
            try:
                samples = await asyncio.to_thread(self.history_store.recent, self.cluster_uuid, history.kind, since)
                history.preload(samples)
            except Exception as e:
                logger.warning(f"Could not read the {history.kind} history of {self.cluster_uuid}: {e}")

    def stop(self) -> None:
        if self._loop:
            self._loop.cancel()
            self._loop = None

    async def _run(self) -> None:
        """Fetch every polled data type whose last fetch started at least its interval ago."""
        while True:
            try:
                now = time.monotonic()
                for data_type in self._fetchers:
                    if data_type in self._inflight or not self.polled(data_type):
                        continue
                    sample = self._samples.get(data_type)
                    if not sample or now - sample.started >= self.wait(data_type):
                        self._start(data_type)
            except Exception:
                logger.exception(f"Polling loop of {self.cluster.cluster_name or self.cluster.url}")
            await asyncio.sleep(POLL_TICK)

    def _start(self, data_type: str) -> asyncio.Task:
        task = self._inflight.get(data_type)
        if not task:
            task = asyncio.create_task(self._collect(data_type))
            self._inflight[data_type] = task
            task.add_done_callback(lambda _: self._inflight.pop(data_type, None))
        return task

    async def read(self, data_type: str, force: bool = False) -> Sample:
        """For the UI: the cached sample (kept fresh by the background loop); fetched now on manual refresh
        (`force`), or when there is none yet and the type is polled. Not polled and nothing cached: an empty
        sample with `error` set."""
        if force:
            return await self.get(data_type, force=True)
        sample = self._samples.get(data_type)
        if sample:
            return sample
        if self.polled(data_type):
            return await self.get(data_type)
        return Sample(error="Background polling of this data is off: refresh to load it")

    def cached(self, data_type: str) -> Optional[Dict[str, Any]]:
        """The data of the cached sample, never fetched (None when there is none or it failed)."""
        sample = self._samples.get(data_type)
        return sample.data if sample else None

    def wait(self, data_type: str) -> float:
        """Seconds between background fetches: the interval, doubled per consecutive failure (at most
        BACKOFF_MAX, never shorter than the interval)."""
        interval = self.interval(data_type)
        failures = self._failures.get(data_type, 0)
        if not failures:
            return interval
        return max(interval, min(interval * 2 ** min(failures, 20), BACKOFF_MAX))

    def next_in(self, data_type: str) -> float:
        """Seconds until the UI should read again: just after the next background sample is expected."""
        sample = self._samples.get(data_type)
        if not self.polled(data_type):
            return OFF_READ_INTERVAL
        if not sample:
            return MIN_NEXT_IN
        due = sample.started + self.wait(data_type) + (sample.duration or 0) + NEXT_IN_MARGIN
        return round(max(MIN_NEXT_IN, due - time.monotonic()), 1)

    def status(self) -> Dict[str, Any]:
        """Per data type: polled, interval, last fetch (time, duration, error), fetching now, consecutive
        failures and seconds until the next try (backoff)."""
        result = {}
        now = time.monotonic()
        for data_type in self._fetchers:
            sample = self._samples.get(data_type)
            failures = self._failures.get(data_type, 0)
            result[data_type] = {
                "polled": self.polled(data_type),
                "interval": self.interval(data_type),
                "collected_at": sample.collected_at if sample else None,
                "duration": sample.duration if sample else None,
                "error": sample.error if sample else None,
                "fetching": data_type in self._inflight,
                "failures": failures,
                "retry_in": round(max(0.0, sample.started + self.wait(data_type) - now), 1)
                if failures and sample else None,
            }
        return result

    async def get(self, data_type: str, force: bool = False) -> Sample:
        """Cached sample if still fresh, otherwise a new one (shared with concurrent requests)."""
        if self.is_auto(data_type) and self.shard_count is None and data_type != "health":
            await self.get("health")  # the auto interval needs the shard count
        sample = self._samples.get(data_type)
        if sample:
            interval = self.interval(data_type)
            max_age = FORCE_MIN_AGE if force else (interval * FRESH_RATIO if interval else float("inf"))
            if time.monotonic() - sample.monotonic < max_age:
                return sample

        # shield: a viewer closing the request does not cancel the fetch for the others
        return await asyncio.shield(self._start(data_type))

    async def hot_threads(self, node_id: str, threads: int) -> Sample:
        """Hot threads of one node, on demand (not polled)."""
        return await self._on_demand(("hot", node_id, threads), lambda: self.cluster.get_hot_threads(
            node_id, threads=threads, interval=HOT_THREADS_INTERVAL, timeout=FETCH_TIMEOUT))

    async def allocation_explain(self, index: str, shard: int, primary: bool, node: Optional[str] = None) -> Sample:
        """Allocation explain of one shard copy, on demand (not polled)."""
        async def fetch() -> Dict[str, Any]:
            return summarize_explain(await self.cluster.allocation_explain(
                index, shard, primary, current_node=node, timeout=FETCH_TIMEOUT))
        return await self._on_demand(("explain", index, shard, primary, node), fetch)

    async def index_detail(self, index: str) -> Sample:
        """Detail of one index (settings, aliases, ILM explain), on demand; list row and shards from the shared
        indices / shards samples (cached ones)."""
        async def fetch() -> Dict[str, Any]:
            raw, indices, shards = await asyncio.gather(
                self.cluster.get_index_detail(index, timeout=FETCH_TIMEOUT), self.read("indices"), self.read("shards"))
            return index_summary.index_detail(raw, index, indices.data, shards.data)
        return await self._on_demand(("index", index), fetch)

    async def health_details(self) -> Sample:
        """Verbose health report of the indicators that are not green in the last advisor sample, on demand."""
        async def fetch() -> Dict[str, Any]:
            report = (self._samples.get("advisor") or Sample()).data or {}
            indicators = (report.get("health_report") or {}).get("indicators") or {}
            names = [n for n, i in indicators.items() if i.get("status") != "green"]
            results = await gather_parts(*(self.cluster.get_health_report(
                feature=n, verbose=True, timeout=FETCH_TIMEOUT) for n in names))
            return {"indicators": advisor.summarize_health_details(dict(zip(names, results)))}
        return await self._on_demand(("health_details",), fetch)

    async def pipeline_detail(self, name: str) -> Sample:
        """Processors of one ingest pipeline (summed over the nodes), on demand; its busiest nodes come from the
        shared ingest sample."""
        async def fetch() -> Dict[str, Any]:
            stats, sample = await asyncio.gather(self.cluster.get_nodes_stats(
                metric=ingest_stats.INGEST_STATS_METRICS, filter_path=ingest_stats.pipeline_filter(name),
                timeout=FETCH_TIMEOUT), self.read("ingest"))
            nodes = ingest_stats.pipeline_nodes(sample.data, name) if sample.data else {"nodes_total": 0, "nodes": []}
            row = next((p for p in sample.data["pipelines"] if p["name"] == name), None) if sample.data else None
            return {"name": name, "pipeline": row, "processors": ingest_stats.summarize_processors(stats, name),
                    **nodes, "nodes_error": sample.error}
        return await self._on_demand(("pipeline", name), fetch)

    async def _on_demand(self, key: Tuple[Any, ...], fetch: Callable[[], Awaitable[Any]]) -> Sample:
        """Fetch requested by a click: several viewers within FORCE_MIN_AGE share one result."""
        sample = self._on_demand_samples.get(key)
        if sample and time.monotonic() - sample.monotonic < FORCE_MIN_AGE:
            return sample
        task = self._on_demand_inflight.get(key)
        if not task:
            async def run() -> Sample:
                try:
                    data, error = await fetch(), None
                except Exception as e:
                    data, error = None, str(e) or type(e).__name__
                result = Sample(data=data, error=error, collected_at=time.time(), monotonic=time.monotonic())
                # only the last result per kind of request is kept (no growing cache)
                for old in [k for k in self._on_demand_samples if k[0] == key[0]]:
                    del self._on_demand_samples[old]
                self._on_demand_samples[key] = result
                return result
            task = asyncio.create_task(run())
            self._on_demand_inflight[key] = task
            task.add_done_callback(lambda _: self._on_demand_inflight.pop(key, None))
        return await asyncio.shield(task)

    async def _collect(self, data_type: str) -> Sample:
        started = time.monotonic()
        try:
            data, error = await self._fetchers[data_type](), None
        except Exception as e:
            data, error = None, str(e) or type(e).__name__
            logger.warning(f"Collecting {data_type} of {self.cluster.cluster_name or self.cluster.url} failed: {error}")
        now = time.monotonic()
        sample = Sample(data=data, error=error, collected_at=time.time(), monotonic=now, started=started,
                        duration=round(now - started, 3))
        self._samples[data_type] = sample
        self._failures[data_type] = self._failures.get(data_type, 0) + 1 if error else 0
        if data and data_type == "health":
            self.shard_count = sum(data.get(k) or 0 for k in ("active_shards", "initializing_shards", "unassigned_shards"))
        elif data and data_type == "shards":
            self.shard_count = data["total"]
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
        at = time.time()
        stats, primaries = await asyncio.gather(
            self.cluster.get_nodes_stats(
                metric=perf_stats.PERF_STATS_METRICS, index_metric=perf_stats.PERF_STATS_INDEX_METRICS,
                filter_path=perf_stats.PERF_STATS_FILTER, timeout=FETCH_TIMEOUT),
            self.cluster.get_primary_indexing(timeout=FETCH_TIMEOUT),
            return_exceptions=True)
        if isinstance(stats, BaseException):
            raise stats
        summary = perf_stats.summarize_perf(stats, self._perf_counters)
        self._perf_counters = summary.pop("counters")
        # cluster-level primaries rate: optional, the node metrics are shown without it
        entries = dict(summary["nodes"])
        summary["cluster"] = None
        if isinstance(primaries, BaseException):
            logger.warning(f"Could not fetch primaries indexing stats of {self.cluster.cluster_name}: {primaries}")
            self._primary_counters = None
        else:
            counters = perf_stats.primary_counters(primaries, at)
            summary["cluster"] = perf_stats.primary_metrics(counters, self._primary_counters)
            self._primary_counters = counters
            entries[perf_stats.CLUSTER_ENTITY] = {"name": perf_stats.CLUSTER_ENTITY_NAME, "metrics": summary["cluster"]}
        self.perf_history.add(at, entries)
        return summary

    async def _fetch_pressure(self) -> Dict[str, Any]:
        stats = await self.cluster.get_nodes_stats(
            metric=pressure_summary.PRESSURE_STATS_METRICS, filter_path=pressure_summary.PRESSURE_STATS_FILTER,
            timeout=FETCH_TIMEOUT)
        summary = pressure_summary.summarize_pressure(stats, self._pressure_counters)
        self._pressure_counters = summary.pop("counters")
        self.pressure_history.add(time.time(), pressure_summary.history_entries(summary["nodes"]))
        return summary

    async def _fetch_shards(self) -> Dict[str, Any]:
        shards, recoveries = await asyncio.gather(
            self.cluster.get_shards_list(timeout=FETCH_TIMEOUT), self.cluster.get_recoveries(timeout=FETCH_TIMEOUT))
        return summarize_shards(shards, recoveries)

    async def _fetch_indices(self) -> Dict[str, Any]:
        cat, streams = await asyncio.gather(
            self.cluster.get_indices_list(timeout=FETCH_TIMEOUT), self.cluster.get_data_streams(timeout=FETCH_TIMEOUT))
        return index_summary.summarize_indices(cat, streams)

    async def _fetch_index_stats(self) -> Dict[str, Any]:
        stats = await self.cluster.get_index_stats(timeout=FETCH_TIMEOUT)
        summary = index_summary.summarize_index_stats(stats, time.time(), self._index_counters)
        self._index_counters = summary.pop("counters")
        return summary

    async def _fetch_ingest(self) -> Dict[str, Any]:
        stats = await self.cluster.get_nodes_stats(
            metric=ingest_stats.INGEST_STATS_METRICS, filter_path=ingest_stats.INGEST_STATS_FILTER,
            timeout=FETCH_TIMEOUT)
        summary = ingest_stats.summarize_ingest(stats, self._ingest_counters)
        self._ingest_counters = summary.pop("counters")
        self.ingest_history.add(time.time(), ingest_stats.history_entries(summary["pipelines"]))
        return summary

    async def _fetch_snapshots(self) -> Dict[str, Any]:
        c, t = self.cluster, FETCH_TIMEOUT
        names = ("slm_status", "policies", "repositories", "running", "recent")
        results = await gather_parts(
            c.get_slm_status(timeout=t), c.get_slm_policies(timeout=t), c.get_repositories(timeout=t),
            c.get_running_snapshots(timeout=t), c.get_recent_snapshots(snapshot_summary.RECENT_SNAPSHOTS, timeout=t))
        return snapshot_summary.summarize(dict(zip(names, results)))

    async def _fetch_jobs(self) -> Dict[str, Any]:
        c, t = self.cluster, FETCH_TIMEOUT
        names = ("transforms", "ml_jobs", "ml_datafeeds", "ccr_stats", "ccr_info")
        results = await gather_parts(
            c.get_transform_stats(timeout=t), c.get_ml_job_stats(timeout=t), c.get_ml_datafeed_stats(timeout=t),
            c.get_ccr_stats(timeout=t), c.get_ccr_info(timeout=t))
        return jobs_summary.summarize(dict(zip(names, results)))

    async def _fetch_advisor(self) -> Dict[str, Any]:
        """Health report (light), cluster settings with the defaults the checks need, ILM errors, TLS certificates,
        license, legacy templates and (at most every VOTING_INTERVAL) voting exclusions. A part that fails is left
        out, its error in `errors`; all failing fails the sample."""
        due = not self._voting or time.monotonic() - self._voting[0] >= VOTING_INTERVAL
        report, settings, ilm, certificates, license_, templates, voting = await gather_parts(
            self.cluster.get_health_report(verbose=False, timeout=FETCH_TIMEOUT),
            self.cluster.get_advisor_settings(timeout=FETCH_TIMEOUT),
            self._fetch_ilm(),
            self.cluster.get_certificates(timeout=FETCH_TIMEOUT),
            self.cluster.get_license(timeout=FETCH_TIMEOUT),
            self.cluster.get_legacy_templates(timeout=FETCH_TIMEOUT),
            self.cluster.get_voting_exclusions(timeout=FETCH_TIMEOUT) if due else asyncio.sleep(0, None))
        if due:
            self._voting = (time.monotonic(), voting)
        voting = self._voting[1] if self._voting else None
        parts = {"health_report": report, "settings": settings, "ilm": ilm, "certificates": certificates,
                 "license": license_, "legacy_templates": templates, "voting": voting}
        errors = {k: str(v) or type(v).__name__ for k, v in parts.items() if isinstance(v, Exception)}
        if len(errors) == len(parts):
            raise RuntimeError("; ".join(f"{k}: {v}" for k, v in errors.items()))
        return {**{k: None if isinstance(v, Exception) else v for k, v in parts.items()}, "errors": errors}

    async def _fetch_ilm(self) -> Dict[str, Any]:
        """ILM explain of the managed indices (fails the part), policies and operation mode (left out on error)."""
        explain, policies, status = await gather_parts(
            self.cluster.get_ilm_explain(timeout=FETCH_TIMEOUT), self.cluster.get_ilm_policies(timeout=FETCH_TIMEOUT),
            self.cluster.get_ilm_status(timeout=FETCH_TIMEOUT))
        if isinstance(explain, Exception):
            raise explain
        return ilm_summary.summarize(explain, policies, status, int(time.time() * 1000))

    async def _fetch_tasks(self) -> Dict[str, Any]:
        return summarize_tasks(await self.cluster.get_tasks(timeout=FETCH_TIMEOUT))

    async def _fetch_settings(self) -> Dict[str, Any]:
        cluster, nodes = await gather_parts(
            self.cluster.get_cluster_settings(timeout=FETCH_TIMEOUT), self.cluster.get_nodes_settings(timeout=FETCH_TIMEOUT))
        return settings_summary.summarize_settings({"cluster": cluster, "nodes": nodes})

    async def _fetch_pending_tasks(self) -> Dict[str, Any]:
        return pending_summary.summarize_pending(await self.cluster.get_pending_tasks(timeout=FETCH_TIMEOUT))
