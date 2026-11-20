# Discovery of Elasticsearch clusters managed by ECK (Elastic Cloud on Kubernetes), read-only.
# One K8sDiscovery per Kubernetes connection: added in the UI (API server URL + token + CA, or an uploaded kubeconfig),
# the kubeconfig file from ELMO_KUBECONFIG (ELMO_K8S_DISCOVERY=1), or the pod's own service account (in-cluster).
# Lists the `Elasticsearch` resources of all namespaces and reads, when a cluster is added, its public CA and
# (for the read-only API key) the `elastic` user secret.

import base64
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

import yaml

from database import DB_PATH
from models import K8sConnectionConfig

logger = logging.getLogger(__name__)

GROUP, VERSION, PLURAL = "elasticsearch.k8s.elastic.co", "v1", "elasticsearches"
ENV_ID, IN_CLUSTER_ID = "env", "in-cluster"

# CA / client certificate data of kubeconfigs is written to files here (the Kubernetes client needs files)
TEMP_DIR = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "k8s-tmp")

# Read-only API key Elmo creates with the `elastic` user (only the key is stored, never the password)
API_KEY_NAME = "elmo-monitor"
API_KEY_ROLE = {
    "elmo_monitor": {
        "cluster": ["monitor", "read_ilm", "read_slm", "monitor_snapshot"],
        "indices": [{"names": ["*"], "privileges": ["monitor", "view_index_metadata"], "allow_restricted_indices": True}],
    }
}


def env_enabled() -> bool:
    """Connection from the kubeconfig file (ELMO_K8S_DISCOVERY=1, file ELMO_KUBECONFIG, default ~/.kube/config)."""
    return os.environ.get("ELMO_K8S_DISCOVERY", "").lower() in ("1", "true", "yes")


def in_pod() -> bool:
    return bool(os.environ.get("KUBERNETES_SERVICE_HOST"))


def env_kubeconfig() -> str:
    return os.environ.get("ELMO_KUBECONFIG") or os.path.expanduser("~/.kube/config")


# --- kubeconfig ---
def parse_kubeconfig(text: str) -> Dict[str, Any]:
    """Parse an uploaded kubeconfig (YAML). Raises ValueError when it is not a kubeconfig."""
    try:
        cfg = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ValueError(f"Not a valid kubeconfig (YAML): {e}")
    if not isinstance(cfg, dict) or not cfg.get("contexts") or not cfg.get("clusters"):
        raise ValueError("Not a valid kubeconfig: no contexts or clusters")
    return cfg


def _named(cfg: Dict[str, Any], section: str, name: Optional[str]) -> Dict[str, Any]:
    return next((e.get(section[:-1]) or {} for e in cfg.get(section) or [] if e.get("name") == name), {})


def kubeconfig_contexts(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Contexts of a kubeconfig with their server and whether Elmo can use them: only token or client certificate
    users; exec / auth-provider users (aws, gcloud, oidc plugins...) would run programs on the Elmo server."""
    contexts = []
    for e in cfg.get("contexts") or []:
        ctx = e.get("context") or {}
        user = _named(cfg, "users", ctx.get("user"))
        supported = not (user.get("exec") or user.get("auth-provider")) and bool(
            user.get("token") or user.get("client-certificate-data") or (user.get("username") and user.get("password")))
        contexts.append({
            "name": e.get("name"),
            "server": _named(cfg, "clusters", ctx.get("cluster")).get("server"),
            "user": ctx.get("user"),
            "supported": supported,
        })
    return contexts


def check_context(cfg: Dict[str, Any], context: Optional[str]) -> str:
    """The context to use (given or current-context); raises ValueError when missing or not supported."""
    context = context or cfg.get("current-context")
    match = next((c for c in kubeconfig_contexts(cfg) if c["name"] == context), None)
    if not match:
        raise ValueError(f"Context {context!r} not found in the kubeconfig")
    if not match["supported"]:
        raise ValueError(f"Context {context!r}: only token or embedded client certificate users are supported "
                         "(no exec / auth-provider plugins, no certificate files)")
    return context


def token_kubeconfig(server: str, token: str, ca_cert: Optional[str], verify: bool) -> Dict[str, Any]:
    """Kubeconfig for an API server URL + bearer token (+ CA), so both connection kinds load the same way."""
    cluster: Dict[str, Any] = {"server": server}
    if not verify:
        cluster["insecure-skip-tls-verify"] = True
    elif ca_cert:
        cluster["certificate-authority-data"] = base64.b64encode(ca_cert.encode()).decode()
    return {
        "apiVersion": "v1", "kind": "Config", "current-context": "elmo",
        "clusters": [{"name": "elmo", "cluster": cluster}],
        "users": [{"name": "elmo", "user": {"token": token}}],
        "contexts": [{"name": "elmo", "context": {"cluster": "elmo", "user": "elmo"}}],
    }


# --- Elasticsearch resources ---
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
        "uid": meta.get("uid"),  # unique per resource: the same cluster seen through several connections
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
    """Kubernetes API access of one connection (kubernetes_asyncio)."""

    def __init__(self, connection: K8sConnectionConfig):
        self.connection = connection

    async def _api(self):
        from kubernetes_asyncio import client, config
        c = self.connection
        configuration = client.Configuration()
        os.makedirs(TEMP_DIR, mode=0o700, exist_ok=True)
        if c.kind == "in_cluster":
            config.load_incluster_config(client_configuration=configuration)
        elif c.kind == "env":
            await config.load_kube_config(config_file=env_kubeconfig(), client_configuration=configuration,
                                          persist_config=False, temp_file_path=TEMP_DIR)
        else:
            if c.kind == "token":
                cfg, context = token_kubeconfig(c.server or "", c.token or "", c.ca_cert, c.verify), "elmo"
            else:
                cfg = parse_kubeconfig(c.kubeconfig or "")
                context = check_context(cfg, c.context)
            await config.load_kube_config_from_dict(cfg, context=context, client_configuration=configuration,
                                                    temp_file_path=TEMP_DIR)
        return client, client.ApiClient(configuration=configuration)

    async def list_clusters(self) -> List[Dict[str, Any]]:
        """All ECK Elasticsearch resources (all namespaces), sorted by namespace and name."""
        client, api = await self._api()
        async with api:
            r = await client.CustomObjectsApi(api).list_cluster_custom_object(GROUP, VERSION, PLURAL, _request_timeout=10)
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


# --- read-only API key ---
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


def error_status(e: Exception) -> Tuple[Optional[int], Optional[str]]:
    """(status, reason) of a Kubernetes API error, else (None, None)."""
    if type(e).__name__ == "ApiException":
        return getattr(e, "status", None), getattr(e, "reason", None)
    return None, None
