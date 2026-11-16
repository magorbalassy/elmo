# Discovery of Elasticsearch clusters managed by ECK (Elastic Cloud on Kubernetes), read-only.
# Enabled with ELMO_K8S_DISCOVERY=1: in a pod with its service account (in-cluster), otherwise with a kubeconfig
# (ELMO_KUBECONFIG, default ~/.kube/config). Lists the `Elasticsearch` resources of all namespaces and reads,
# when a cluster is added, its public CA and (for the read-only API key) the `elastic` user secret.

import base64
import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

GROUP, VERSION, PLURAL = "elasticsearch.k8s.elastic.co", "v1", "elasticsearches"

# Read-only API key Elmo creates with the `elastic` user (only the key is stored, never the password)
API_KEY_NAME = "elmo-monitor"
API_KEY_ROLE = {
    "elmo_monitor": {
        "cluster": ["monitor", "read_ilm"],
        "indices": [{"names": ["*"], "privileges": ["monitor", "view_index_metadata"], "allow_restricted_indices": True}],
    }
}


async def create_api_key(cluster: Any) -> Dict[str, str]:
    """Create the read-only API key (cluster: a connected HttpCluster with the `elastic` user). Returns id + encoded."""
    r = await cluster.request("POST", "/_security/api_key", body={
        "name": API_KEY_NAME, "role_descriptors": API_KEY_ROLE, "metadata": {"created_by": "elmo"},
    })
    return {"id": r["id"], "encoded": r["encoded"]}


async def invalidate_api_key(cluster: Any, key_id: str) -> None:
    await cluster.request("DELETE", "/_security/api_key", body={"ids": [key_id]})


def api_key_id(encoded: str) -> Optional[str]:
    """Id of an encoded API key (base64 of "id:key"); None when it is not in that form."""
    try:
        key_id, _, secret = base64.b64decode(encoded, validate=True).decode().partition(":")
    except ValueError:
        return None
    return key_id if key_id and secret else None


async def is_elmo_api_key(cluster: Any, key_id: str) -> bool:
    """True for a valid key that Elmo created (name + metadata), never for keys an admin entered."""
    keys = (await cluster.request("GET", "/_security/api_key", params={"id": key_id})).get("api_keys", [])
    return any(k.get("name") == API_KEY_NAME and (k.get("metadata") or {}).get("created_by") == "elmo"
               and not k.get("invalidated") for k in keys)


def enabled() -> bool:
    return os.environ.get("ELMO_K8S_DISCOVERY", "").lower() in ("1", "true", "yes")


def service_url(item: Dict[str, Any]) -> str:
    """URL of the cluster's HTTP service inside Kubernetes (ECK: <name>-es-http, https unless TLS is disabled)."""
    meta, spec = item["metadata"], item.get("spec") or {}
    tls = ((spec.get("http") or {}).get("tls") or {}).get("selfSignedCertificate") or {}
    scheme = "http" if tls.get("disabled") else "https"
    return f"{scheme}://{meta['name']}-es-http.{meta['namespace']}.svc:9200"


def summarize(item: Dict[str, Any]) -> Dict[str, Any]:
    """One discovered cluster for the UI (from the Elasticsearch resource; no secrets)."""
    meta, spec, status = item["metadata"], item.get("spec") or {}, item.get("status") or {}
    node_sets = [{"name": n.get("name"), "count": n.get("count", 0)} for n in spec.get("nodeSets") or []]
    return {
        "namespace": meta["namespace"],
        "name": meta["name"],
        "version": status.get("version") or spec.get("version"),
        "health": status.get("health") or "unknown",
        "phase": status.get("phase") or "",
        "available_nodes": status.get("availableNodes", 0),
        "nodes": sum(n["count"] or 0 for n in node_sets),
        "node_sets": node_sets,
        "url": service_url(item),
        "created": meta.get("creationTimestamp"),
    }


def _secret_value(secret: Any, key: str) -> Optional[str]:
    value = (secret.data or {}).get(key)
    return base64.b64decode(value).decode() if value else None


class K8sDiscovery:
    """Kubernetes API access for the discovery (kubernetes_asyncio, imported only when enabled)."""

    def __init__(self, kubeconfig: Optional[str] = None):
        self.kubeconfig = kubeconfig or os.environ.get("ELMO_KUBECONFIG") or os.path.expanduser("~/.kube/config")
        self._loaded = False

    async def _api(self):
        from kubernetes_asyncio import client, config
        if not self._loaded:
            if os.environ.get("KUBERNETES_SERVICE_HOST"):
                config.load_incluster_config()
            else:
                await config.load_kube_config(config_file=self.kubeconfig)
            self._loaded = True
        return client, client.ApiClient()

    async def list_clusters(self) -> List[Dict[str, Any]]:
        """All ECK Elasticsearch resources (all namespaces), sorted by namespace and name."""
        client, api = await self._api()
        async with api:
            r = await client.CustomObjectsApi(api).list_cluster_custom_object(GROUP, VERSION, PLURAL)
        return sorted((summarize(i) for i in r.get("items", [])), key=lambda c: (c["namespace"], c["name"]))

    async def get_cluster(self, namespace: str, name: str) -> Dict[str, Any]:
        """One cluster with its public CA (secret <name>-es-http-certs-public, ca.crt; None when TLS is off)."""
        client, api = await self._api()
        async with api:
            item = await client.CustomObjectsApi(api).get_namespaced_custom_object(GROUP, VERSION, namespace, PLURAL, name)
            cluster = summarize(item)
            cluster["ca_cert"] = None
            if cluster["url"].startswith("https://"):
                secret = await client.CoreV1Api(api).read_namespaced_secret(f"{name}-es-http-certs-public", namespace)
                cluster["ca_cert"] = _secret_value(secret, "ca.crt")
        return cluster

    async def elastic_password(self, namespace: str, name: str) -> str:
        """Password of the `elastic` superuser ECK created (secret <name>-es-elastic-user)."""
        client, api = await self._api()
        async with api:
            secret = await client.CoreV1Api(api).read_namespaced_secret(f"{name}-es-elastic-user", namespace)
        password = _secret_value(secret, "elastic")
        if not password:
            raise ValueError(f"No elastic user password in secret {namespace}/{name}-es-elastic-user")
        return password
