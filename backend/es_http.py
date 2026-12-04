# Version-independent Elasticsearch access over plain HTTP (elastic_transport, the HTTP layer of the official clients).
# HttpCluster has the same methods as ElasticCluster (elastic_cluster.py, official 9.x client); a subclass per
# Elasticsearch version (ElasticCluster8, ...) overrides only the calls that differ on that version.

import base64
import dataclasses
import logging
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union
from urllib.parse import quote

from elastic_transport import ApiResponseMeta, AsyncTransport
from elastic_transport.client_utils import url_to_node_config
from elasticsearch.exceptions import HTTP_EXCEPTIONS, ApiError

import ilm_summary
import jobs_summary
import perf_stats
from elastic_cluster import RECENT_SNAPSHOTS_FILTER, RUNNING_SNAPSHOTS_FILTER, build_ssl_context
from gather import gather_parts

logger = logging.getLogger(__name__)

Params = Mapping[str, Any]


def _param(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(str(v) for v in value)
    return str(value)


def _query(params: Optional[Params]) -> str:
    """Query string; None values left out, booleans as true / false, lists comma separated."""
    parts = [f"{k}={quote(_param(v), safe=',*.')}" for k, v in (params or {}).items() if v is not None]
    return "?" + "&".join(parts) if parts else ""


def _path(name: str) -> str:
    """Index / node names in a URL path (wildcards and comma lists kept)."""
    return quote(name, safe=",*")


def _error(meta: ApiResponseMeta, body: Any) -> ApiError:
    """Same exceptions and messages as the official client (elasticsearch.exceptions)."""
    message: Any = str(body)
    if isinstance(body, dict):
        error = body.get("error", message)
        message = error["type"] if isinstance(error, dict) and "type" in error else error
    return HTTP_EXCEPTIONS.get(meta.status, ApiError)(message=message, meta=meta, body=body)


class HttpCluster:
    """Elasticsearch cluster over plain JSON HTTP (accepted by every version). Same constructor, attributes and
    methods as ElasticCluster, so the collector and the API use both the same way."""

    def __init__(
        self,
        url: str,
        username: Optional[str] = None,
        password: Optional[str] = None,
        api_key: Optional[Union[str, Tuple[str, str]]] = None,
        bearer_token: Optional[str] = None,
        verify_certs: bool = True,
        ca_cert: Optional[str] = None,
        client_cert: Optional[str] = None,
        client_key: Optional[str] = None,
        ssl_show_warn: bool = False,
        timeout: int = 30
    ):
        """No network call here, `await connect()` fetches the cluster info. Raises ValueError for invalid
        certificates/keys. Auth priority: basic > api_key > bearer_token."""
        self.url = url.strip().rstrip("/")
        self.version: Optional[str] = None
        self.major_version: Optional[int] = None
        self.cluster_name: Optional[str] = None
        self.cluster_uuid: Optional[str] = None
        self.timeout = timeout

        headers = {"accept": "application/json"}
        if username and password:
            headers["authorization"] = "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        elif api_key:
            encoded = api_key if isinstance(api_key, str) else base64.b64encode(f"{api_key[0]}:{api_key[1]}".encode()).decode()
            headers["authorization"] = f"ApiKey {encoded}"
        elif bearer_token:
            headers["authorization"] = f"Bearer {bearer_token}"

        node = url_to_node_config(self.url)  # like the official client (https defaults to 443, http needs a port)
        node = dataclasses.replace(node, headers={**node.headers, **headers}, request_timeout=timeout,
                                   ssl_show_warn=ssl_show_warn)
        if node.scheme == "https":
            node = dataclasses.replace(node, ssl_context=build_ssl_context(verify_certs, ca_cert, client_cert, client_key))
        self.transport = AsyncTransport([node])

    async def request(self, method: str, path: str, params: Optional[Params] = None, body: Any = None,
                      timeout: Optional[float] = None, accept: Optional[str] = None) -> Any:
        """One request; raises the official client's exceptions on an error status.
        With a timeout (seconds): single attempt, no retries."""
        extra: Dict[str, Any] = {"request_timeout": timeout, "max_retries": 0} if timeout else {}
        headers = {"accept": accept} if accept else {}
        if body is not None:
            headers["content-type"] = "application/json"
        meta, data = await self.transport.perform_request(
            method, path + _query(params), body=body, headers=headers or None, **extra)
        if not 200 <= meta.status < 300:
            raise _error(meta, data)
        return data

    async def get(self, path: str, params: Optional[Params] = None, timeout: Optional[float] = None, **kw) -> Any:
        return await self.request("GET", path, params, timeout=timeout, **kw)

    async def connect(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Fetch cluster info and store version, name and uuid. Raises on connection/auth errors.
        With a timeout (seconds): single attempt, no retries."""
        info = await self.info(timeout=timeout)
        self.version = info.get("version", {}).get("number")
        self.major_version = int(self.version.split(".")[0]) if self.version else None
        self.cluster_name = info.get("cluster_name")
        self.cluster_uuid = info.get("cluster_uuid")
        return info

    async def close(self) -> None:
        await self.transport.close()

    # ------------------------------------------------------------------
    # Calls (same names, arguments and results as ElasticCluster)
    # ------------------------------------------------------------------

    async def ping(self) -> bool:
        try:
            meta, _ = await self.transport.perform_request("HEAD", "/")
            return 200 <= meta.status < 300
        except Exception:
            return False

    async def info(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/", timeout=timeout)

    async def health(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_cluster/health", timeout=timeout)

    def get_version(self) -> Tuple[Optional[str], Optional[int]]:
        return self.version, self.major_version

    async def get_indices(self) -> List[Dict[str, Any]]:
        return await self.get("/_cat/indices", {"format": "json"})

    async def get_nodes(self) -> List[Dict[str, Any]]:
        return await self.get("/_cat/nodes", {"format": "json"})

    async def get_shards(self) -> List[Dict[str, Any]]:
        return await self.get("/_cat/shards", {"format": "json"})

    async def get_nodes_stats(self, metric: Optional[str] = None, timeout: Optional[float] = None,
                              index_metric: Optional[str] = None,
                              filter_path: Optional[List[str]] = None) -> Dict[str, Any]:
        path = "/_nodes/stats"
        if metric:
            path += f"/{_path(metric)}"
            if index_metric:
                path += f"/{_path(index_metric)}"
        return await self.get(path, {"filter_path": filter_path}, timeout)

    async def get_nodes_info(self, metric: Optional[str] = None, timeout: Optional[float] = None,
                             filter_path: Optional[List[str]] = None) -> Dict[str, Any]:
        path = f"/_nodes/{_path(metric)}" if metric else "/_nodes"
        return await self.get(path, {"filter_path": filter_path}, timeout)

    async def get_master_id(self, timeout: Optional[float] = None) -> Optional[str]:
        master = await self.get("/_cat/master", {"format": "json", "h": "id"}, timeout)
        return master[0].get("id") if master else None

    async def get_shards_list(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        return await self.get("/_cat/shards", {
            "format": "json", "bytes": "b", "time": "ms",
            "h": "index,shard,prirep,state,docs,store,node,unassigned.reason,unassigned.for,unassigned.details"}, timeout)

    async def get_recoveries(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        return await self.get("/_cat/recovery", {
            "format": "json", "active_only": True, "bytes": "b", "time": "ms",
            "h": "index,shard,time,type,stage,source_node,target_node,files_percent,bytes_percent,"
                 "bytes_total,bytes_recovered,translog_ops_percent"}, timeout)

    async def get_indices_list(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        return await self.get("/_cat/indices", {
            "format": "json", "bytes": "b", "expand_wildcards": "all",
            "h": "health,status,index,pri,rep,docs.count,docs.deleted,store.size,pri.store.size,creation.date"}, timeout)

    async def get_data_streams(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_data_stream/*", {
            "expand_wildcards": "all",
            "filter_path": "data_streams.name,data_streams.indices.index_name,data_streams.hidden,data_streams.system,"
                           "data_streams.status,data_streams.template,data_streams.ilm_policy,data_streams.generation"}, timeout)

    async def get_index_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_stats/indexing,search", {
            "level": "indices", "expand_wildcards": "all",
            "filter_path": "indices.*.primaries.indexing.index_total,indices.*.total.search.query_total"}, timeout)

    async def get_primary_indexing(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_stats/indexing", {"expand_wildcards": "all",
                                                   "filter_path": perf_stats.PRIMARY_STATS_FILTER}, timeout)

    async def get_index_detail(self, index: str, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Settings (flat), aliases, ILM explain and mapping of one index; a part that fails is returned as its error."""
        name = _path(index)
        settings, aliases, ilm, mapping = await gather_parts(
            self.get(f"/{name}/_settings", {"flat_settings": True}, timeout),
            self.get(f"/{name}/_alias", None, timeout),
            self.get(f"/{name}/_ilm/explain", None, timeout),
            self.get(f"/{name}/_mapping", None, timeout))
        part = lambda r: {"error": str(r) or type(r).__name__} if isinstance(r, Exception) else r  # noqa: E731
        return {"settings": part(settings), "aliases": part(aliases), "ilm": part(ilm), "mapping": part(mapping)}

    async def allocation_explain(self, index: str, shard: int, primary: bool, current_node: Optional[str] = None,
                                 timeout: Optional[float] = None) -> Dict[str, Any]:
        body = {"index": index, "shard": shard, "primary": primary}
        if current_node:
            body["current_node"] = current_node
        return await self.request("POST", "/_cluster/allocation/explain", body=body, timeout=timeout)

    async def get_hot_threads(self, node_id: str, threads: int = 3, interval: str = "500ms",
                              timeout: Optional[float] = None) -> str:
        return await self.get(f"/_nodes/{_path(node_id)}/hot_threads",
                              {"threads": threads, "interval": interval, "ignore_idle_threads": True},
                              timeout, accept="text/plain")

    async def get_tasks(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_tasks", {"detailed": True, "group_by": "nodes"}, timeout)

    async def get_pending_tasks(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_cluster/pending_tasks", None, timeout)

    async def get_cluster_settings(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_cluster/settings", {"flat_settings": True, "include_defaults": True}, timeout)

    async def get_nodes_settings(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_nodes/settings", {"flat_settings": True, "filter_path": "nodes.*.name,nodes.*.settings"},
                              timeout)

    async def get_health_report(self, feature: Optional[str] = None, verbose: bool = False,
                                timeout: Optional[float] = None) -> Dict[str, Any]:
        path = f"/_health_report/{_path(feature)}" if feature else "/_health_report"
        return await self.get(path, {"verbose": verbose}, timeout)

    async def get_advisor_settings(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_cluster/settings", {
            "include_defaults": True,
            "filter_path": "persistent,transient,defaults.cluster.routing.allocation.disk,defaults.cluster.max_shards_per_node"},
            timeout)

    async def get_ilm_explain(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/*,.*/_ilm/explain", {"only_managed": True, "filter_path": ilm_summary.EXPLAIN_FILTER},
                              timeout)

    async def get_ilm_policies(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_ilm/policy", {"filter_path": ilm_summary.POLICY_FILTER}, timeout)

    async def get_ilm_status(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_ilm/status", None, timeout)

    async def get_voting_exclusions(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        body = await self.get("/_cluster/state/metadata", {
            "local": True, "filter_path": "metadata.cluster_coordination.voting_config_exclusions"}, timeout)
        return ((body or {}).get("metadata") or {}).get("cluster_coordination", {}).get("voting_config_exclusions") or []

    async def get_certificates(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        return await self.get("/_ssl/certificates", None, timeout)

    async def get_license(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_license", None, timeout)

    async def get_legacy_templates(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_template", {"filter_path": "*.index_patterns"}, timeout)

    async def get_slm_status(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_slm/status", None, timeout)

    async def get_slm_policies(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_slm/policy", None, timeout)

    async def get_repositories(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_snapshot", None, timeout)

    async def get_running_snapshots(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_snapshot/_status", {"filter_path": RUNNING_SNAPSHOTS_FILTER}, timeout)

    async def get_recent_snapshots(self, size: int, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_snapshot/*/*", {
            "sort": "start_time", "order": "desc", "size": size, "index_names": False,
            "filter_path": RECENT_SNAPSHOTS_FILTER}, timeout)

    async def get_transform_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_transform/_all/_stats", {"size": jobs_summary.MAX_JOBS,
                                                          "filter_path": jobs_summary.TRANSFORM_FILTER}, timeout)

    async def get_ml_job_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_ml/anomaly_detectors/_stats", {"filter_path": jobs_summary.ML_JOB_FILTER}, timeout)

    async def get_ml_datafeed_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_ml/datafeeds/_stats", {"filter_path": jobs_summary.DATAFEED_FILTER}, timeout)

    async def get_ccr_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_ccr/stats", {"filter_path": jobs_summary.CCR_FILTER}, timeout)

    async def get_ccr_info(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return await self.get("/_all/_ccr/info", None, timeout)

    async def get_nodes_jvm(self) -> Dict[str, Any]:
        return await self.get("/_nodes/jvm")

    async def get_aliases(self, index: str = "*") -> List[Dict[str, Any]]:
        return await self.get(f"/_cat/aliases/{_path(index)}", {"format": "json"})


class ElasticCluster8(HttpCluster):
    """Elasticsearch 8.x: overrides only what differs from the common calls."""
