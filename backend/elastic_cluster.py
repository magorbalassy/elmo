# Class with high level API interface for Elasticsearch clusters
# Uses the official elasticsearch-py 9.x async client (Elasticsearch 9 first, 8 later)

import asyncio
import logging
import os
import ssl
import tempfile
from typing import Optional, Union, Tuple, Dict, Any, List

from elasticsearch import AsyncElasticsearch

import ilm_summary
import jobs_summary
import perf_stats
from gather import gather_parts

logger = logging.getLogger(__name__)

# Snapshots: only the fields the snapshots page uses
RUNNING_SNAPSHOTS_FILTER = ("snapshots.snapshot,snapshots.repository,snapshots.state,snapshots.shards_stats,"
                            "snapshots.stats.start_time_in_millis,snapshots.stats.total,snapshots.stats.processed")
RECENT_SNAPSHOTS_FILTER = ("total,remaining,snapshots.snapshot,snapshots.repository,snapshots.state,"
                           "snapshots.start_time_in_millis,snapshots.end_time_in_millis,snapshots.duration_in_millis,"
                           "snapshots.shards,snapshots.metadata.policy,snapshots.reason")


def _body(response: Any) -> Any:
    """Convert ObjectApiResponse/ListApiResponse to plain dict/list for Pydantic serialization."""
    return response.body if hasattr(response, "body") else response


def build_ssl_context(
    verify_certs: bool = True,
    ca_cert: Optional[str] = None,
    client_cert: Optional[str] = None,
    client_key: Optional[str] = None,
) -> ssl.SSLContext:
    """SSL context from PEM contents. Raises ValueError for invalid certificates/keys."""
    ctx = ssl.create_default_context()
    # No strict RFC 5280 checks (default since Python 3.13): they reject e.g. older/internal CAs without key usage.
    # Chain, expiry and hostname are still verified. Same behavior on every Python version (like curl/Kibana).
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    if not verify_certs:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    elif ca_cert:
        try:
            ctx.load_verify_locations(cadata=ca_cert)
        except (ssl.SSLError, ValueError) as e:
            raise ValueError(f"Invalid CA certificate: {e}")
    if client_cert or client_key:
        if not (client_cert and client_key):
            raise ValueError("Client certificate and client key are both required for mTLS")
        # load_cert_chain only reads files: write them to a private temp dir, removed right after loading
        with tempfile.TemporaryDirectory(prefix="elmo-mtls-") as tmp:
            cert_file, key_file = os.path.join(tmp, "cert.pem"), os.path.join(tmp, "key.pem")
            for path, content in ((cert_file, client_cert), (key_file, client_key)):
                with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
                    f.write(content)
            try:
                ctx.load_cert_chain(cert_file, key_file)
            except ssl.SSLError as e:
                raise ValueError(f"Invalid client certificate or key (or they do not match): {e}")
    return ctx


class ElasticCluster:

    def __init__(
        self,
        url: str,
        # Basic auth
        username: Optional[str] = None,
        password: Optional[str] = None,
        # API key auth (encoded string or tuple (id, api_key))
        api_key: Optional[Union[str, Tuple[str, str]]] = None,
        # Bearer token auth
        bearer_token: Optional[str] = None,
        # SSL/TLS options (PEM contents, not file paths)
        verify_certs: bool = True,
        ca_cert: Optional[str] = None,
        client_cert: Optional[str] = None,
        client_key: Optional[str] = None,
        ssl_show_warn: bool = False,
        # Other options
        timeout: int = 30
    ):
        """
        Initialize the async Elasticsearch client. No network call is made here,
        call `await connect()` to fetch cluster info (version, name, uuid).

        Auth options (mutually exclusive, first match wins):
        - username + password  -> basic auth
        - api_key              -> API key auth (string or tuple)
        - bearer_token         -> Bearer token auth
        - client_cert + client_key -> mTLS (can combine with basic/api_key)

        SSL options (https only, PEM contents):
        - verify_certs=True (default): verify server cert against system CAs and ca_cert
        - verify_certs=False: accept self-signed (insecure)
        - ca_cert: custom CA certificate(s)
        - client_cert + client_key: mTLS client certificate
        Invalid certificates/keys raise ValueError.
        """

        self.url = url.strip().rstrip("/")
        self.version: Optional[str] = None
        self.major_version: Optional[int] = None
        self.cluster_name: Optional[str] = None
        self.cluster_uuid: Optional[str] = None

        client_kwargs: Dict[str, Any] = {
            "hosts": [self.url],
            "request_timeout": timeout,
            "ssl_show_warn": ssl_show_warn,
        }

        # SSL / TLS
        if self.url.lower().startswith("https://"):
            client_kwargs["ssl_context"] = build_ssl_context(verify_certs, ca_cert, client_cert, client_key)

        # Auth (priority: basic > api_key > bearer_token)
        if username and password:
            client_kwargs["basic_auth"] = (username, password)
        elif api_key:
            client_kwargs["api_key"] = api_key
        elif bearer_token:
            client_kwargs["bearer_auth"] = bearer_token

        self.client = AsyncElasticsearch(**client_kwargs)

    async def connect(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Fetch cluster info and store version, name and uuid. Raises on connection/auth errors.
        With a timeout (seconds): single attempt, no retries."""
        info = await self.info(timeout=timeout)
        self.version = info.get("version", {}).get("number")
        self.major_version = int(self.version.split(".")[0]) if self.version else None
        self.cluster_name = info.get("cluster_name")
        self.cluster_uuid = info.get("cluster_uuid")
        if self.major_version is not None and self.major_version != 9:
            logger.warning(f"Cluster {self.cluster_name} at {self.url} runs {self.version}, only 9.x is supported for now")
        return info

    async def close(self) -> None:
        """Close the underlying HTTP connections."""
        await self.client.close()

    # ------------------------------------------------------------------
    # Cluster info / health
    # ------------------------------------------------------------------

    async def ping(self) -> bool:
        """Check cluster connectivity."""
        return await self.client.ping()

    def _quick(self, timeout: Optional[float]) -> AsyncElasticsearch:
        """Client for quick checks: with a timeout, a single attempt (no retries), so an unreachable
        cluster costs at most `timeout` seconds instead of timeout x (1 + retries)."""
        return self.client.options(request_timeout=timeout, max_retries=0) if timeout else self.client

    async def info(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Get cluster info. With a timeout (seconds): single attempt, no retries."""
        return _body(await self._quick(timeout).info())

    async def health(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Get cluster health. With a timeout (seconds): single attempt, no retries."""
        return _body(await self._quick(timeout).cluster.health())

    def get_version(self) -> Tuple[Optional[str], Optional[int]]:
        """Return (version_string, major_version_int)."""
        return self.version, self.major_version

    async def get_indices(self) -> List[Dict[str, Any]]:
        """Get list of indices."""
        return _body(await self.client.cat.indices(format="json"))

    async def get_nodes(self) -> List[Dict[str, Any]]:
        """Get list of nodes."""
        return _body(await self.client.cat.nodes(format="json"))

    async def get_shards(self) -> List[Dict[str, Any]]:
        """Get list of shards."""
        return _body(await self.client.cat.shards(format="json"))

    async def get_nodes_stats(self, metric: Optional[str] = None, timeout: Optional[float] = None,
                              index_metric: Optional[str] = None,
                              filter_path: Optional[List[str]] = None) -> Dict[str, Any]:
        """Get node stats. With a timeout (seconds): single attempt, no retries.

        Values are _all, _none, indices, os, process, jvm, thread_pool, fs,
        transport, http, breaker, script, discovery, ingest, adaptive_selection,
        script_cache, indexing_pressure, repositories, or allocations.
        """
        return _body(await self._quick(timeout).nodes.stats(
            metric=metric, index_metric=index_metric, filter_path=filter_path))

    async def get_nodes_info(self, metric: Optional[str] = None, timeout: Optional[float] = None,
                             filter_path: Optional[List[str]] = None) -> Dict[str, Any]:
        """Get node info (static: version, roles, os, jvm, ...)."""
        return _body(await self._quick(timeout).nodes.info(metric=metric, filter_path=filter_path))

    async def get_master_id(self, timeout: Optional[float] = None) -> Optional[str]:
        """Node id of the elected master."""
        master = _body(await self._quick(timeout).cat.master(format="json", h="id"))
        return master[0].get("id") if master else None

    async def get_shards_list(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """All shards with state, docs, size (bytes), node and unassigned reason / duration / details (_cat/shards)."""
        return _body(await self._quick(timeout).cat.shards(
            format="json", bytes="b", time="ms",
            h="index,shard,prirep,state,docs,store,node,unassigned.reason,unassigned.for,unassigned.details"))

    async def get_recoveries(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """Shard recoveries in progress (relocations, replica builds, snapshot restores...), bytes and ms."""
        return _body(await self._quick(timeout).cat.recovery(
            format="json", active_only=True, bytes="b", time="ms",
            h="index,shard,time,type,stage,source_node,target_node,files_percent,bytes_percent,"
              "bytes_total,bytes_recovered,translog_ops_percent"))

    async def get_indices_list(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """All indices (hidden too) with health, status, shard counts, docs, sizes (bytes), creation (_cat/indices)."""
        return _body(await self._quick(timeout).cat.indices(
            format="json", bytes="b", expand_wildcards="all",
            h="health,status,index,pri,rep,docs.count,docs.deleted,store.size,pri.store.size,creation.date"))

    async def get_data_streams(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Data streams (hidden too) with their backing indices (the last one is the write index)."""
        return _body(await self._quick(timeout).indices.get_data_stream(
            name="*", expand_wildcards="all",
            filter_path="data_streams.name,data_streams.indices.index_name,data_streams.hidden,data_streams.system,"
                        "data_streams.status,data_streams.template,data_streams.ilm_policy,data_streams.generation"))

    async def get_index_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Indexing / search counters per index (only the counters used for the rates)."""
        return _body(await self._quick(timeout).indices.stats(
            metric="indexing,search", level="indices", expand_wildcards="all",
            filter_path="indices.*.primaries.indexing.index_total,indices.*.total.search.query_total"))

    async def get_primary_indexing(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Indexing counters of the primaries, summed over all indices (hidden ones too: data stream backing indices)."""
        return _body(await self._quick(timeout).indices.stats(
            metric="indexing", expand_wildcards="all", filter_path=perf_stats.PRIMARY_STATS_FILTER))

    async def get_index_detail(self, index: str, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Settings (flat), aliases, ILM explain and mapping of one index; a part that fails is returned as its error."""
        client = self._quick(timeout)
        settings, aliases, ilm, mapping = await gather_parts(
            client.indices.get_settings(index=index, flat_settings=True),
            client.indices.get_alias(index=index),
            client.ilm.explain_lifecycle(index=index),
            client.indices.get_mapping(index=index))
        part = lambda r: {"error": str(r) or type(r).__name__} if isinstance(r, Exception) else _body(r)  # noqa: E731
        return {"settings": part(settings), "aliases": part(aliases), "ilm": part(ilm), "mapping": part(mapping)}

    async def allocation_explain(self, index: str, shard: int, primary: bool, current_node: Optional[str] = None,
                                 timeout: Optional[float] = None) -> Dict[str, Any]:
        """Why a shard copy is unassigned / where it is allowed to be (_cluster/allocation/explain)."""
        return _body(await self._quick(timeout).cluster.allocation_explain(
            index=index, shard=shard, primary=primary, current_node=current_node))

    async def get_hot_threads(self, node_id: str, threads: int = 3, interval: str = "500ms",
                              timeout: Optional[float] = None) -> str:
        """Hot threads of one node (plain text), idle threads left out."""
        return _body(await self._quick(timeout).nodes.hot_threads(
            node_id=node_id, threads=threads, interval=interval, ignore_idle_threads=True))

    async def get_tasks(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Running tasks with descriptions, grouped by node (gives the node names too)."""
        return _body(await self._quick(timeout).tasks.list(detailed=True, group_by="nodes"))

    async def get_pending_tasks(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Cluster-level changes waiting for the master (create index, mapping updates, shard started...)."""
        return _body(await self._quick(timeout).cluster.pending_tasks())

    async def get_cluster_settings(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Persistent and transient cluster settings with the defaults (flat)."""
        return _body(await self._quick(timeout).cluster.get_settings(flat_settings=True, include_defaults=True))

    async def get_nodes_settings(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Settings set explicitly on each node (elasticsearch.yml, -E), flat."""
        return _body(await self._quick(timeout).nodes.info(
            metric="settings", flat_settings=True, filter_path="nodes.*.name,nodes.*.settings"))

    async def get_health_report(self, feature: Optional[str] = None, verbose: bool = False,
                                timeout: Optional[float] = None) -> Dict[str, Any]:
        """_health_report (all indicators, or one `feature`); verbose=False is the light one meant for polling."""
        return _body(await self._quick(timeout).health_report(feature=feature, verbose=verbose))

    async def get_advisor_settings(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Persistent / transient cluster settings and the defaults the advisor needs (disk watermarks,
        shards per node), nested (flat keys can not be trimmed with filter_path)."""
        return _body(await self._quick(timeout).cluster.get_settings(
            include_defaults=True,
            filter_path="persistent,transient,defaults.cluster.routing.allocation.disk,defaults.cluster.max_shards_per_node"))

    async def get_ilm_explain(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """ILM explain of all managed indices ("*,.*": also hidden ones like data stream backing indices)."""
        return _body(await self._quick(timeout).ilm.explain_lifecycle(
            index="*,.*", only_managed=True, filter_path=ilm_summary.EXPLAIN_FILTER))

    async def get_ilm_policies(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """ILM policies: phases with min_age and actions (without the indices using them)."""
        return _body(await self._quick(timeout).ilm.get_lifecycle(filter_path=ilm_summary.POLICY_FILTER))

    async def get_ilm_status(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        return _body(await self._quick(timeout).ilm.get_status())

    async def get_voting_exclusions(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """Voting configuration exclusions, from the answering node's own copy of the cluster state (local:
        no load on the master; the metadata is large on big clusters, so asked rarely)."""
        body = _body(await self._quick(timeout).cluster.state(
            metric="metadata", local=True, filter_path="metadata.cluster_coordination.voting_config_exclusions"))
        return ((body or {}).get("metadata") or {}).get("cluster_coordination", {}).get("voting_config_exclusions") or []

    async def get_certificates(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """TLS certificates (transport / HTTP keystores, CAs) of the node that answers (_ssl/certificates)."""
        return _body(await self._quick(timeout).ssl.certificates())

    async def get_license(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """License type, status and expiry."""
        return _body(await self._quick(timeout).license.get())

    async def get_legacy_templates(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Legacy index templates (_template) with their index patterns."""
        return _body(await self._quick(timeout).indices.get_template(filter_path="*.index_patterns"))

    async def get_slm_status(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """SLM operation mode (RUNNING / STOPPING / STOPPED)."""
        return _body(await self._quick(timeout).slm.get_status())

    async def get_slm_policies(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """SLM policies with schedule, last success / failure, next run and stats."""
        return _body(await self._quick(timeout).slm.get_lifecycle())

    async def get_repositories(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Snapshot repositories with type and settings."""
        return _body(await self._quick(timeout).snapshot.get_repository())

    async def get_running_snapshots(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Snapshots in progress with shard counts and bytes done (_snapshot/_status, no per-index details)."""
        return _body(await self._quick(timeout).snapshot.status(filter_path=RUNNING_SNAPSHOTS_FILTER))

    async def get_recent_snapshots(self, size: int, timeout: Optional[float] = None) -> Dict[str, Any]:
        """The `size` newest snapshots over all repositories, without index names."""
        return _body(await self._quick(timeout).snapshot.get(
            repository="*", snapshot="*", sort="start_time", order="desc", size=size, index_names=False,
            filter_path=RECENT_SNAPSHOTS_FILTER))

    async def get_transform_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Stats of all transforms (state, reason, node, checkpointing, health)."""
        return _body(await self._quick(timeout).transform.get_transform_stats(
            transform_id="_all", size=jobs_summary.MAX_JOBS, filter_path=jobs_summary.TRANSFORM_FILTER))

    async def get_ml_job_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Stats of all anomaly detection jobs."""
        return _body(await self._quick(timeout).ml.get_job_stats(filter_path=jobs_summary.ML_JOB_FILTER))

    async def get_ml_datafeed_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Stats of all datafeeds."""
        return _body(await self._quick(timeout).ml.get_datafeed_stats(filter_path=jobs_summary.DATAFEED_FILTER))

    async def get_ccr_stats(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """CCR follower shard stats."""
        return _body(await self._quick(timeout).ccr.stats(filter_path=jobs_summary.CCR_FILTER))

    async def get_ccr_info(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """All follower indices with their status (active / paused)."""
        return _body(await self._quick(timeout).ccr.follow_info(index="_all"))

    async def get_nodes_jvm(self) -> Dict[str, Any]:
        """Get nodes JVM info (flags, compressed pointers, etc)."""
        # _nodes/jvm corresponds to nodes.info with metric='jvm'
        return _body(await self.client.nodes.info(metric="jvm"))

    async def get_aliases(self, index: str = "*") -> List[Dict[str, Any]]:
        """Get index aliases."""
        return _body(await self.client.cat.aliases(name=index, format="json"))


# Example usage: ES_URL=https://host:9200 ES_USERNAME=elastic ES_PASSWORD=... python elastic_cluster.py
if __name__ == "__main__":
    async def main():
        cl = ElasticCluster(
            url=os.environ.get("ES_URL", "https://localhost:9200"),
            username=os.environ.get("ES_USERNAME", "elastic"),
            password=os.environ.get("ES_PASSWORD", "changeme"),
            verify_certs=False,
        )
        try:
            await cl.connect()
            print(f"Cluster version: {cl.version} (major: {cl.major_version})")
            print(f"Ping: {await cl.ping()}")
            print(f"Health: {await cl.health()}")
        finally:
            await cl.close()

    asyncio.run(main())
