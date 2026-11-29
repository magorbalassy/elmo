# API to serve data from Elasticsearch clusters to an Angular UI, using FastAPI and async calls.
# Can store and reload Elastic cluster connection config items.
# Logger defined here but the elastic_cluster.py should use it as well

# Configure logging example
# logging.basicConfig(
#     level=logging.INFO,
#     format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s'
# )
# logger = logging.getLogger(__name__)
import asyncio
import json
import logging
import os
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple, Union
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Depends, Header, Query
from pydantic import BaseModel
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRouter # Add import

from config import CORS_ORIGINS
from elastic_cluster import ElasticCluster
from es_http import ElasticCluster8, HttpCluster
from ldap import LDAPAuthenticator
import ldap_settings
from ldap_settings import LdapSettingsStore
import k8s_discovery
from k8s_discovery import (API_KEY_NAME, ENV_ID, IN_CLUSTER_ID, K8sDiscovery, api_key_id, create_api_key,
                           invalidate_api_key, is_elmo_api_key)
from k8s_store import K8sStore
import llm_client
from llm_store import LlmStore
from models import (ChatRequest, ClusterConfig, ClusterRequest, K8sClusterRequest, K8sConnectionConfig,
                    K8sConnectionRequest, KubeconfigRequest, LdapSettingsRequest, LdapTestUserRequest,
                    LlmEndpointConfig, LlmEndpointRequest)
from models import StandardResponse, LoginRequest, LoginResponse, User, ChangePasswordRequest
from database import init_db
from local_auth import LocalAuth
from session_store import SessionStore
from cluster_store import ClusterStore
from poll_store import AUTO_TYPES, DEFAULT_INTERVALS, MAX_INTERVAL, MIN_INTERVAL, PollStore, auto_interval
import history_settings
from history_settings import HistorySettingsStore
from history_store import HistoryStore, choose_resolution, retention
from index_summary import index_list
import advisor
import ingest_stats
import pressure_summary
from collector import ClusterCollector, Sample, node_shards, shard_list, split_hot_threads, task_list

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s'
)
logger = logging.getLogger(__name__)

# Short timeout for startup connect and the clusters overview, so one unreachable cluster does not slow them down
LIST_HEALTH_TIMEOUT = 5
# Connection test when adding/editing a cluster
CONNECT_TEST_TIMEOUT = 10
# Raw node stats (not collected): single attempt, no retries
NODES_TIMEOUT = 10

# --- Global State ---
init_db()  # create/upgrade schema before the stores are used
active_clusters: Dict[str, Union[ElasticCluster, HttpCluster]] = {}
local_auth = LocalAuth()
session_store = SessionStore()
cluster_store = ClusterStore()
poll_store = PollStore()
history_settings_store = HistorySettingsStore()
history_store = HistoryStore(history_settings_store.get)
collectors: Dict[str, ClusterCollector] = {}
ldap_store = LdapSettingsStore()
k8s_store = K8sStore()
llm_store = LlmStore()


# --- Auth Dependencies ---
async def get_session_user(authorization: Optional[str] = Header(None)) -> User:
    """Validate session token from Authorization header and return the user (fresh from the DB for local users)."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Authorization header missing")

    parts = authorization.split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=401, detail="Invalid authorization header format")

    token = parts[1]
    user_data = session_store.get(token)

    if not user_data:
        raise HTTPException(status_code=401, detail="Invalid or expired session")

    # LDAP users: groups/roles as resolved at login, kept for the session lifetime
    if user_data.get("source") == "ldap":
        return User(**user_data)

    user = local_auth.get_user(user_data["username"])
    if not user or user.disabled:
        raise HTTPException(status_code=401, detail="User is disabled or removed")
    return user


async def get_current_user(user: User = Depends(get_session_user)) -> User:
    """Like get_session_user, but blocks users who still have to change their password."""
    if user.must_change_password:
        raise HTTPException(status_code=403, detail="Password change required")
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    """Only users with the admin role (e.g. adding/removing clusters)."""
    if "admin" not in user.roles:
        raise HTTPException(status_code=403, detail="Admin role required")
    return user


def ldap_login(ldap_auth: LDAPAuthenticator, username: str, password: str) -> Tuple[Optional[User], Optional[str]]:
    """Authenticate against LDAP (blocking, run in a thread). Returns (user, error)."""
    ldap_user = ldap_auth.authenticate(username, password)
    if not ldap_user:
        return None, None
    roles = ldap_auth.roles(ldap_user)
    if not roles:
        logger.warning(f"LDAP user {username} authenticated but is in no Elmo group (groups: {ldap_user.groups})")
        return None, "Not authorized to use Elmo"
    return User(
        username=ldap_user.username,
        name=ldap_user.name,
        email=ldap_user.email,
        groups=ldap_user.groups,
        roles=roles,
        source="ldap",
    ), None


# --- Helpers ---
# Client class per Elasticsearch major version; 9 and unknown versions use ElasticCluster (official 9.x client)
VERSION_CLASSES = {8: ElasticCluster8}


def init_cluster(config: ClusterConfig, cls: type = ElasticCluster) -> Union[ElasticCluster, HttpCluster]:
    """Create the cluster client (no network call). Raises ValueError for invalid certificates/keys."""
    logger.info(f"Initializing cluster: {config.name} at {config.url}")
    return cls(
        url=config.url,
        username=config.username,
        password=config.password,
        api_key=config.api_key,
        verify_certs=config.verify_certs,
        ca_cert=config.ca_cert,
        client_cert=config.client_cert,
        client_key=config.client_key,
    )


def _clean(value: Optional[str]) -> Optional[str]:
    value = value.strip() if value else None
    return value or None


def build_config(req: ClusterRequest, existing: Optional[ClusterConfig] = None) -> ClusterConfig:
    """Cluster config from a UI request. With `existing` (edit), empty secrets keep the stored values.
    Raises ValueError for missing/invalid fields."""
    url = req.url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")

    auth = req.auth_type or ("basic" if _clean(req.username) else "api_key" if _clean(req.api_key) else "none")
    username = password = api_key = None
    if auth == "basic":
        username = _clean(req.username)
        password = req.password or (existing.password if existing else None)
        if not username or not password:
            raise ValueError("Username and password are required")
    elif auth == "api_key":
        api_key = _clean(req.api_key) or (existing.api_key if existing else None)
        if not api_key:
            raise ValueError("API key is required")

    ca_cert = _clean(req.ca_cert)
    if ca_cert and "-----BEGIN CERTIFICATE-----" not in ca_cert:
        raise ValueError("CA certificate must be in PEM format (-----BEGIN CERTIFICATE-----)")
    client_cert = _clean(req.client_cert)
    # The client key is kept only together with a client certificate
    client_key = (_clean(req.client_key) or (existing.client_key if existing else None)) if client_cert else None
    if client_cert and not client_key:
        raise ValueError("Client key is required with a client certificate")
    if _clean(req.client_key) and not client_cert:
        raise ValueError("Client certificate is required with a client key")

    return ClusterConfig(
        k8s_connection=existing.k8s_connection if existing else None,
        k8s_namespace=existing.k8s_namespace if existing else None,
        k8s_name=existing.k8s_name if existing else None,
        k8s_uid=existing.k8s_uid if existing else None,
        cluster_uuid=existing.cluster_uuid if existing else None,
        name=_clean(req.name),
        url=url,
        username=username,
        password=password,
        api_key=api_key,
        verify_certs=req.verify_certs,
        ca_cert=ca_cert,
        client_cert=client_cert,
        client_key=client_key,
    )


def public_config(config: ClusterConfig) -> dict:
    """Cluster config for the UI: secrets replaced by flags."""
    auth_type = "basic" if config.username else "api_key" if config.api_key else "none"
    return {
        "cluster_uuid": config.cluster_uuid,
        "name": config.name,
        "url": config.url,
        "auth_type": auth_type,
        "username": config.username,
        "has_password": bool(config.password),
        "has_api_key": bool(config.api_key),
        "verify_certs": config.verify_certs,
        "ca_cert": config.ca_cert,
        "client_cert": config.client_cert,
        "has_client_key": bool(config.client_key),
        "k8s_connection": config.k8s_connection,
        "k8s_namespace": config.k8s_namespace,
        "k8s_name": config.k8s_name,
    }


async def connect_new(config: ClusterConfig, timeout: float = CONNECT_TEST_TIMEOUT) -> Union[ElasticCluster, HttpCluster]:
    """Read the version with a plain HTTP call (works on every version), then create and connect the client
    class for that version (fetch uuid/version). Closes the clients and raises on failure."""
    probe = init_cluster(config, HttpCluster)
    try:
        await probe.connect(timeout=timeout)
    finally:
        await probe.close()
    cluster = init_cluster(config, VERSION_CLASSES.get(probe.major_version, ElasticCluster))
    try:
        await cluster.connect(timeout=timeout)
        if not cluster.cluster_uuid:
            raise ValueError("Could not retrieve cluster_uuid from Elasticsearch")
        return cluster
    except Exception:
        await cluster.close()
        raise


async def reconnect(cluster_uuid: str, timeout: float) -> Union[ElasticCluster, HttpCluster]:
    """Connect a stored cluster with the client class of its version and replace its current client
    (not connected yet, e.g. unreachable at startup). Raises on failure (the current client stays)."""
    config = cluster_store.get(cluster_uuid)
    if not config:
        raise ValueError("Cluster not found")
    cluster = await connect_new(config, timeout)
    old = active_clusters.get(cluster_uuid)
    active_clusters[cluster_uuid] = cluster
    get_collector(cluster_uuid)  # polling continues with the new client
    if old:
        await old.close()
    return cluster


async def connect_pending(every: float = 60) -> None:
    """Connect the clusters whose client is not connected yet (startup, unreachable) with the client class of
    their version: right away, then every `every` seconds."""
    while True:
        pending = [uuid for uuid, cl in active_clusters.items() if cl.version is None]
        await asyncio.gather(*(reconnect(uuid, LIST_HEALTH_TIMEOUT) for uuid in pending), return_exceptions=True)
        await asyncio.sleep(every)


async def maintain_history(every: float = 60) -> None:
    """History rollups and cleanup (on the store's thread), once a minute."""
    while True:
        await asyncio.sleep(every)
        history_store.maintain()


async def history_series(collector: ClusterCollector, history, keys: List[str], since: float, start: float,
                         end: float, resolution: int, node: Optional[str] = None,
                         only: Optional[set] = None) -> Optional[Dict[str, Any]]:
    """History of `keys`: after `since` (live charts, appending), or the window [start, end] (0 = now). Resolution:
    -1 = by the window (history_store.choose_resolution), 0 = each sample, 60 / 300 = 1 / 5 minute points.
    Full detail comes from memory while it holds the window (last 2 hours), else from the store."""
    if not keys:
        return None
    now = time.time()
    lower = since or start
    upper = end or now
    if resolution not in (0, 60, 300):
        resolution = choose_resolution(lower, upper, now, history_settings_store.get(collector.cluster_uuid)) if lower else 0
    oldest = history.oldest()
    if resolution == 0 and (lower == 0 or (oldest is not None and lower >= oldest)):
        return history.series(keys, lower, node, only, end or None)
    return await asyncio.to_thread(history_store.series, collector.cluster_uuid, history.kind, keys, resolution,
                                   lower, upper, node, only, bool(since))


def get_collector(cluster_uuid: str) -> Optional[ClusterCollector]:
    """Collector of an active cluster; a new one when the cluster client was replaced (edit)."""
    cluster = active_clusters.get(cluster_uuid)
    if not cluster:
        stop_collector(cluster_uuid)
        return None
    collector = collectors.get(cluster_uuid)
    if not collector or collector.cluster is not cluster:
        stop_collector(cluster_uuid)
        collector = ClusterCollector(cluster, lambda: poll_store.get(cluster_uuid),
                                     lambda data_type: poll_store.is_polled(cluster_uuid, data_type),
                                     history_store=history_store, cluster_uuid=cluster_uuid)
        collectors[cluster_uuid] = collector
        collector.start()
    return collector


def stop_collector(cluster_uuid: str) -> None:
    """Stop the background polling of a cluster (removed / client replaced)."""
    collector = collectors.pop(cluster_uuid, None)
    if collector:
        collector.stop()


def sample_response(collector: ClusterCollector, data_type: str, sample: Sample) -> StandardResponse:
    """Collected data + collection time + background polling: interval, on / off, seconds until the UI
    should read again (just after the next sample)."""
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    return StandardResponse(success=True, data={
        **sample.data,
        "poll_interval": collector.interval(data_type),
        "polled": collector.polled(data_type),
        "next_in": collector.next_in(data_type),
        "collected_at": sample.collected_at,
    })


async def collected(cluster_uuid: str, data_type: str, refresh: bool) -> StandardResponse:
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    return sample_response(collector, data_type, await collector.read(data_type, force=refresh))


# --- Lifecycle ---
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Cleanup expired sessions on startup
    session_store.cleanup_expired()

    configs = cluster_store.list()
    logger.info(f"Loading {len(configs)} clusters from the database")

    for cfg in configs:
        try:
            cluster = init_cluster(cfg)
            if cfg.cluster_uuid:
                active_clusters[cfg.cluster_uuid] = cluster
            else:
                logger.warning(f"Cluster {cfg.name} has no UUID, skipping")
        except Exception as e:
            logger.error(f"Could not initialize cluster {cfg.name}: {e}")

    # Background polling of every cluster (as configured per cluster and data type)
    for cluster_uuid in list(active_clusters):
        get_collector(cluster_uuid)
    connecting = asyncio.create_task(connect_pending())
    maintaining = asyncio.create_task(maintain_history())

    yield

    connecting.cancel()
    maintaining.cancel()
    for cluster_uuid in list(collectors):
        stop_collector(cluster_uuid)
    await asyncio.to_thread(history_store.flush, 10)  # queued history writes
    await asyncio.gather(*(cl.close() for cl in active_clusters.values()), return_exceptions=True)
    active_clusters.clear()


app = FastAPI(lifespan=lifespan, title="Elmo API")

# Create API Router to scope backend routes under /api
api_router = APIRouter(prefix="/api")

# CORS only for explicitly configured origins (ELMO_CORS_ORIGINS). Not needed when the UI is
# served by the backend or through the dev server proxy.
if CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type"],
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    errors = []
    for error in exc.errors():
        errors.append({
            "loc": list(error.get("loc", [])),
            "msg": error.get("msg", ""),
            "type": error.get("type", "")
        })
    return JSONResponse(
        status_code=422,
        content={"success": False, "error": "Validation error", "data": {"details": errors}}
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc):
    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "error": exc.detail}
    )


# =============================================================================
# PUBLIC ENDPOINTS
# =============================================================================

@api_router.post("/login", response_model=LoginResponse)
async def login(credentials: LoginRequest):
    """Authenticate user and return session token.
    Local users first (break-glass admin); LDAP only for usernames that are not local users."""
    user = local_auth.authenticate(credentials.username, credentials.password)
    ldap_auth = ldap_store.authenticator()
    if not user and ldap_auth and not local_auth.get_user(credentials.username):
        user, error = await asyncio.to_thread(ldap_login, ldap_auth, credentials.username, credentials.password)
        if error:
            return LoginResponse(success=False, error=error)
    if not user:
        return LoginResponse(success=False, error="Invalid username or password")
    
    token = session_store.create(user.model_dump())
    logger.info(f"User {user.username} logged in")
    
    return LoginResponse(success=True, user=user, token=token)


@api_router.get("/health", response_model=StandardResponse)
async def health():
    """Health check endpoint."""
    return StandardResponse(success=True, message="OK")


# =============================================================================
# PROTECTED ENDPOINTS
# =============================================================================

@api_router.post("/logout", response_model=StandardResponse)
async def logout(
    authorization: Optional[str] = Header(None),
    current_user: User = Depends(get_session_user)
):
    """Logout and invalidate session."""
    token = authorization.split()[1]
    session_store.delete(token)
    logger.info(f"User {current_user.username} logged out")
    return StandardResponse(success=True, message="Logged out")


@api_router.get("/me", response_model=StandardResponse)
async def get_me(current_user: User = Depends(get_session_user)):
    """Get current user info."""
    return StandardResponse(success=True, data=current_user.model_dump())


@api_router.post("/me/password", response_model=StandardResponse)
async def change_password(request: ChangePasswordRequest, current_user: User = Depends(get_session_user)):
    """Change the password of the logged-in local user."""
    if current_user.source != "local":
        return StandardResponse(success=False, error="Password of LDAP users is managed in LDAP")
    ok, error = local_auth.change_password(current_user.username, request.current_password, request.new_password)
    if not ok:
        return StandardResponse(success=False, error=error)
    user = local_auth.get_user(current_user.username)
    return StandardResponse(success=True, message="Password changed", data=user.model_dump() if user else None)


# --- Cluster Endpoints (Protected) ---

@api_router.get("/clusters", response_model=StandardResponse)
async def get_clusters_list(current_user: User = Depends(get_current_user)):
    """Configured clusters from the database, without contacting them (instant).
    version / cluster_name are the last known values; the live status comes from /clusters/{uuid}/status."""
    clusters = []
    for cfg in cluster_store.list():
        cluster = active_clusters.get(cfg.cluster_uuid)
        clusters.append({
            "cluster_uuid": cfg.cluster_uuid,
            "name": cfg.name,
            "url": cfg.url,
            "version": cluster.version if cluster else None,
            "cluster_name": cluster.cluster_name if cluster else None,
        })
    return StandardResponse(success=True, data={"clusters": clusters})


def card_summary(collector: Optional[ClusterCollector], health: Dict[str, Any]) -> Dict[str, Any]:
    """Clusters page card: nodes and shards from the health just fetched, heap / disk (fullest node), rates and
    advisor counts from the cached samples (never fetched; None when there is none)."""
    nodes = (collector.cached("nodes") if collector else None) or {}
    node_list = nodes.get("nodes") or []
    totals = nodes.get("totals") or {}
    worst = lambda key: max((n[key] for n in node_list if n.get(key) is not None), default=None)  # noqa: E731
    counts = None
    if collector and collector.cached("advisor") is not None:
        result = advisor.evaluate(nodes or None, collector.cached("health"), collector.cached("shards"),
                                  collector.cached("advisor"), snapshots=collector.cached("snapshots"),
                                  indices=collector.cached("indices"), jobs=collector.cached("jobs"))
        counts = {sev: result["counts"][sev] for sev in ("critical", "warning")}
    return {
        "nodes": health.get("number_of_nodes"),
        "shards": health.get("active_shards"),
        "unassigned": health.get("unassigned_shards"),
        "heap_max_percent": worst("heap_percent"),
        "disk_max_percent": worst("disk_percent"),
        "index_rate": totals.get("index_rate"),
        "search_rate": totals.get("search_rate"),
        "advisor": counts,
    }


@api_router.get("/clusters/{cluster_uuid}/status", response_model=StandardResponse)
async def get_cluster_status(cluster_uuid: str, current_user: User = Depends(get_current_user)):
    """Live status of one cluster (connect if needed + health), at most LIST_HEALTH_TIMEOUT per call."""
    cluster = active_clusters.get(cluster_uuid)
    if not cluster:
        if cluster_store.get(cluster_uuid):
            return StandardResponse(success=True, data={
                "cluster_uuid": cluster_uuid, "status": "error",
                "error": "Cluster client could not be initialized, check the connection settings"
            })
        return StandardResponse(success=False, error="Cluster not found")

    try:
        # Clusters that were unreachable at startup get their info fetched now
        if cluster.version is None:
            cluster = await reconnect(cluster_uuid, LIST_HEALTH_TIMEOUT)
        health_info = await cluster.health(timeout=LIST_HEALTH_TIMEOUT)
        return StandardResponse(success=True, data={
            "cluster_uuid": cluster_uuid,
            "version": cluster.version,
            "cluster_name": cluster.cluster_name,
            "status": "connected",
            "health": health_info.get("status", "unknown"),
            "summary": card_summary(get_collector(cluster_uuid), health_info),
        })
    except Exception as e:
        return StandardResponse(success=True, data={"cluster_uuid": cluster_uuid, "status": "error", "error": str(e)})


@api_router.post("/clusters", response_model=StandardResponse)
async def add_cluster(req: ClusterRequest, current_user: User = Depends(require_admin)):
    """Test the connection and persist a new cluster configuration."""
    try:
        config = build_config(req)
        logger.info(f"Testing connection to {config.name}...")
        new_cluster = await connect_new(config)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        logger.error(f"Connection failed for {req.name}: {e}")
        return StandardResponse(success=False, error=f"Connection failed: {e}")

    cluster_uuid = new_cluster.cluster_uuid
    if cluster_uuid in active_clusters:
        await new_cluster.close()
        return StandardResponse(success=False, error=f"Cluster with UUID {cluster_uuid} already configured")
    return register_cluster(config, new_cluster, current_user)


def register_cluster(config: ClusterConfig, new_cluster: Union[ElasticCluster, HttpCluster], user: User) -> StandardResponse:
    """Persist a new, connected cluster and start its background polling."""
    cluster_uuid = new_cluster.cluster_uuid
    config.cluster_uuid = cluster_uuid
    cluster_store.save(config)
    active_clusters[cluster_uuid] = new_cluster
    get_collector(cluster_uuid)  # start background polling
    logger.info(f"User {user.username} added cluster {config.name}")
    return StandardResponse(
        success=True,
        message=f"Cluster {config.name} added successfully",
        data={"cluster_uuid": cluster_uuid, "name": config.name, "cluster_name": new_cluster.cluster_name}
    )


@api_router.post("/clusters/test", response_model=StandardResponse)
async def test_cluster(req: ClusterRequest, current_user: User = Depends(require_admin)):
    """Test connection settings without saving. With cluster_uuid, empty secrets use the stored ones."""
    existing = cluster_store.get(req.cluster_uuid) if req.cluster_uuid else None
    if req.cluster_uuid and not existing:
        return StandardResponse(success=False, error="Cluster not found")
    try:
        cluster = await connect_new(build_config(req, existing))
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        return StandardResponse(success=False, error=f"Connection failed: {e}")
    await cluster.close()
    return StandardResponse(
        success=True,
        message=f"Connected to {cluster.cluster_name} (version {cluster.version})",
        data={"cluster_uuid": cluster.cluster_uuid, "cluster_name": cluster.cluster_name, "version": cluster.version}
    )


# --- Kubernetes (ECK) discovery ---
def _error_text(e: Exception) -> str:
    """Short error text; Kubernetes API errors as status + reason (not the whole response)."""
    if getattr(e, "status", None) and getattr(e, "reason", None) and type(e).__name__ == "ApiException":
        return f"Kubernetes API: {e.status} {e.reason}"
    return str(e)


def k8s_connections() -> List[K8sConnectionConfig]:
    """All Kubernetes connections: in-cluster (Elmo runs in a pod), the ELMO_KUBECONFIG file (ELMO_K8S_DISCOVERY=1)
    and the ones added in the UI."""
    connections = []
    if k8s_discovery.in_pod():
        connections.append(K8sConnectionConfig(id=IN_CLUSTER_ID, name="In-cluster (service account)", kind="in_cluster",
                                               disabled=k8s_store.in_cluster_disabled()))
    if k8s_discovery.env_enabled():
        connections.append(K8sConnectionConfig(id=ENV_ID, name=f"Kubeconfig file ({k8s_discovery.env_kubeconfig()})", kind="env"))
    return connections + k8s_store.list()


def k8s_connection(connection_id: Optional[str]) -> K8sDiscovery:
    """Discovery of one (enabled) connection; raises ValueError when it does not exist."""
    connection = next((c for c in k8s_connections() if c.id == connection_id and not c.disabled), None)
    if not connection:
        raise ValueError("Kubernetes connection not found")
    return K8sDiscovery(connection)


def public_connection(c: K8sConnectionConfig) -> dict:
    """Connection for the UI: secrets replaced by flags; env / in_cluster are not editable."""
    server = c.server
    if c.kind == "kubeconfig" and c.kubeconfig:
        with suppress(ValueError):
            cfg = k8s_discovery.parse_kubeconfig(c.kubeconfig)
            server = next((x["server"] for x in k8s_discovery.kubeconfig_contexts(cfg)
                           if x["name"] == (c.context or cfg.get("current-context"))), None)
    return {
        "id": c.id, "name": c.name, "kind": c.kind, "server": server, "ca_cert": c.ca_cert, "verify": c.verify,
        "context": c.context, "has_token": bool(c.token), "has_kubeconfig": bool(c.kubeconfig),
        "editable": c.kind in ("token", "kubeconfig"), "disabled": c.disabled,
    }


def build_connection(req: K8sConnectionRequest, existing: Optional[K8sConnectionConfig] = None) -> K8sConnectionConfig:
    """Connection from a UI request. With `existing` (edit), empty token / kubeconfig keep the stored values."""
    name = _clean(req.name)
    if not name:
        raise ValueError("Name is required")
    same_kind = existing if existing and existing.kind == req.kind else None
    if req.kind == "token":
        server, token = _clean(req.server), _clean(req.token) or (same_kind.token if same_kind else None)
        if not server or not server.lower().startswith("https://"):
            raise ValueError("API server URL must start with https://")
        if not token:
            raise ValueError("Token is required")
        ca_cert = _clean(req.ca_cert)
        if ca_cert and "-----BEGIN CERTIFICATE-----" not in ca_cert:
            raise ValueError("CA certificate must be in PEM format (-----BEGIN CERTIFICATE-----)")
        return K8sConnectionConfig(id=existing.id if existing else secrets.token_hex(8), name=name, kind="token",
                                   server=server, token=token, ca_cert=ca_cert if req.verify else None, verify=req.verify)
    kubeconfig = req.kubeconfig if _clean(req.kubeconfig) else (same_kind.kubeconfig if same_kind else None)
    if not kubeconfig:
        raise ValueError("Kubeconfig is required")
    context = k8s_discovery.check_context(k8s_discovery.parse_kubeconfig(kubeconfig), _clean(req.context))
    return K8sConnectionConfig(id=existing.id if existing else secrets.token_hex(8), name=name, kind="kubeconfig",
                               kubeconfig=kubeconfig, context=context)


def k8s_added() -> Dict[Any, str]:
    """Resource uid (or, for clusters added before uids were stored, (connection, namespace, name)) -> cluster_uuid
    of the clusters added from the discovery."""
    added: Dict[Any, str] = {}
    for c in cluster_store.list():
        if c.k8s_name:
            added[c.k8s_uid or (c.k8s_connection, c.k8s_namespace, c.k8s_name)] = c.cluster_uuid
    return added


def added_uuid(added: Dict[Any, str], uid: Optional[str], refs: List[Tuple[str, str, str]]) -> Optional[str]:
    """cluster_uuid when the resource is already added (by uid, else by one of its (connection, namespace, name))."""
    return added.get(uid) or next((added[r] for r in refs if r in added), None)


@api_router.get("/k8s/connections", response_model=StandardResponse)
async def k8s_connections_list(current_user: User = Depends(require_admin)):
    return StandardResponse(success=True, data={"connections": [public_connection(c) for c in k8s_connections()]})


@api_router.post("/k8s/kubeconfig/contexts", response_model=StandardResponse)
async def k8s_kubeconfig_contexts(req: KubeconfigRequest, current_user: User = Depends(require_admin)):
    """Contexts of an uploaded kubeconfig, for the context picker (nothing is stored)."""
    try:
        cfg = k8s_discovery.parse_kubeconfig(req.kubeconfig)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    return StandardResponse(success=True, data={"contexts": k8s_discovery.kubeconfig_contexts(cfg),
                                                "current": cfg.get("current-context")})


async def test_connection(connection: K8sConnectionConfig) -> int:
    """Number of Elasticsearch resources the connection can list; raises on failure."""
    return len(await K8sDiscovery(connection).list_clusters())


@api_router.post("/k8s/connections/test", response_model=StandardResponse)
async def k8s_connection_test(req: K8sConnectionRequest, current_user: User = Depends(require_admin)):
    """Test connection settings without saving (lists the Elasticsearch resources). With id: stored secrets."""
    existing = k8s_store.get(req.id) if req.id else None
    try:
        count = await test_connection(build_connection(req, existing))
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        return StandardResponse(success=False, error=f"Connection failed: {_error_text(e)}")
    return StandardResponse(success=True, message=f"Connected: {count} Elasticsearch resource(s) found")


@api_router.post("/k8s/connections", response_model=StandardResponse)
async def k8s_connection_add(req: K8sConnectionRequest, current_user: User = Depends(require_admin)):
    """Test and save a new Kubernetes connection."""
    try:
        connection = build_connection(req)
        await test_connection(connection)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        return StandardResponse(success=False, error=f"Connection failed: {_error_text(e)}")
    k8s_store.save(connection)
    logger.info(f"User {current_user.username} added Kubernetes connection {connection.name}")
    return StandardResponse(success=True, message=f"Connection {connection.name} added", data=public_connection(connection))


@api_router.put("/k8s/connections/{connection_id}", response_model=StandardResponse)
async def k8s_connection_update(connection_id: str, req: K8sConnectionRequest, current_user: User = Depends(require_admin)):
    """Change a connection added in the UI (tested before saving)."""
    existing = k8s_store.get(connection_id)
    if not existing:
        return StandardResponse(success=False, error="Kubernetes connection not found")
    try:
        connection = build_connection(req, existing)
        await test_connection(connection)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        return StandardResponse(success=False, error=f"Connection failed: {_error_text(e)}")
    k8s_store.save(connection)
    logger.info(f"User {current_user.username} updated Kubernetes connection {connection.name}")
    return StandardResponse(success=True, message=f"Connection {connection.name} updated", data=public_connection(connection))


@api_router.delete("/k8s/connections/{connection_id}", response_model=StandardResponse)
async def k8s_connection_delete(connection_id: str, current_user: User = Depends(require_admin)):
    """Remove a connection added in the UI. Clusters added through it stay (they connect to Elasticsearch directly)."""
    if not k8s_store.delete(connection_id):
        return StandardResponse(success=False, error="Kubernetes connection not found")
    logger.info(f"User {current_user.username} deleted Kubernetes connection {connection_id}")
    return StandardResponse(success=True, message="Connection removed")


class InClusterUpdate(BaseModel):
    enabled: bool


@api_router.put("/k8s/in-cluster", response_model=StandardResponse)
async def k8s_in_cluster_set(update: InClusterUpdate, current_user: User = Depends(require_admin)):
    """Turn the automatic in-cluster connection on / off."""
    k8s_store.set_in_cluster_disabled(not update.enabled)
    return StandardResponse(success=True)


# --- LLM endpoints ("Ask AI") ---
DEFAULT_BASE_URLS = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com"}


def public_endpoint(e: LlmEndpointConfig) -> dict:
    """Endpoint for the UI: everything but the API key."""
    return {**e.model_dump(exclude={"api_key"}), "has_key": bool(e.api_key)}


def build_endpoint(req: LlmEndpointRequest, existing: Optional[LlmEndpointConfig] = None) -> LlmEndpointConfig:
    """Endpoint from a UI request; on edit an empty key keeps the stored one. Raises ValueError."""
    name, model = _clean(req.name), _clean(req.model)
    base_url = (_clean(req.base_url) or DEFAULT_BASE_URLS[req.provider]).rstrip("/")
    if not name:
        raise ValueError("Name is required")
    if not model:
        raise ValueError("Model is required")
    if not base_url.lower().startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    return LlmEndpointConfig(
        id=existing.id if existing else secrets.token_hex(8), name=name, provider=req.provider, base_url=base_url,
        model=model, api_key=_clean(req.api_key) or (existing.api_key if existing else None), max_tokens=req.max_tokens,
        viewers=req.viewers, verify_certs=req.verify_certs)


async def test_llm(endpoint: LlmEndpointConfig) -> StandardResponse:
    try:
        answer = await llm_client.test_endpoint(endpoint)
    except llm_client.TokenLimitRejected as e:
        return StandardResponse(success=False, error=f"Test failed: {e}", data={"token_limit": True})
    except Exception as e:
        return StandardResponse(success=False, error=f"Test failed: {str(e) or type(e).__name__}")
    return StandardResponse(success=True, message=f"Model answered: {answer or '(empty answer)'}")


def can_use(endpoint: LlmEndpointConfig, user: User) -> bool:
    return endpoint.viewers or "admin" in user.roles


@api_router.get("/llm/endpoints", response_model=StandardResponse)
async def llm_endpoints_list(current_user: User = Depends(require_admin)):
    return StandardResponse(success=True, data={"endpoints": [public_endpoint(e) for e in llm_store.list()],
                                                "default_urls": DEFAULT_BASE_URLS})


@api_router.post("/llm/endpoints/test", response_model=StandardResponse)
async def llm_endpoint_test(req: LlmEndpointRequest, current_user: User = Depends(require_admin)):
    """Test endpoint settings without saving (a tiny chat). With id: the stored key is used."""
    existing = llm_store.get(req.id) if req.id else None
    try:
        endpoint = build_endpoint(req, existing)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    return await test_llm(endpoint)


@api_router.post("/llm/endpoints", response_model=StandardResponse)
async def llm_endpoint_add(req: LlmEndpointRequest, current_user: User = Depends(require_admin)):
    """Save a new endpoint (not tested: the Test button does that)."""
    try:
        endpoint = build_endpoint(req)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    llm_store.save(endpoint)
    logger.info(f"User {current_user.username} added LLM endpoint {endpoint.name}")
    return StandardResponse(success=True, message=f"Endpoint {endpoint.name} added", data=public_endpoint(endpoint))


@api_router.put("/llm/endpoints/{endpoint_id}", response_model=StandardResponse)
async def llm_endpoint_update(endpoint_id: str, req: LlmEndpointRequest, current_user: User = Depends(require_admin)):
    existing = llm_store.get(endpoint_id)
    if not existing:
        return StandardResponse(success=False, error="LLM endpoint not found")
    try:
        endpoint = build_endpoint(req, existing)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    llm_store.save(endpoint)
    logger.info(f"User {current_user.username} updated LLM endpoint {endpoint.name}")
    return StandardResponse(success=True, message=f"Endpoint {endpoint.name} updated", data=public_endpoint(endpoint))


@api_router.post("/llm/endpoints/{endpoint_id}/clear_max_tokens", response_model=StandardResponse)
async def llm_endpoint_clear_max_tokens(endpoint_id: str, current_user: User = Depends(require_admin)):
    """Remove the endpoint's Max tokens (offered when the model accepts neither max tokens field)."""
    existing = llm_store.get(endpoint_id)
    if not existing:
        return StandardResponse(success=False, error="LLM endpoint not found")
    llm_store.save(existing.model_copy(update={"max_tokens": None}))
    logger.info(f"User {current_user.username} cleared Max tokens of LLM endpoint {existing.name}")
    return StandardResponse(success=True, message=f"Max tokens of {existing.name} removed")


@api_router.delete("/llm/endpoints/{endpoint_id}", response_model=StandardResponse)
async def llm_endpoint_delete(endpoint_id: str, current_user: User = Depends(require_admin)):
    if not llm_store.delete(endpoint_id):
        return StandardResponse(success=False, error="LLM endpoint not found")
    logger.info(f"User {current_user.username} deleted LLM endpoint {endpoint_id}")
    return StandardResponse(success=True, message="Endpoint removed")


@api_router.get("/llm/available", response_model=StandardResponse)
async def llm_available(current_user: User = Depends(get_current_user)):
    """Endpoints the user can ask (no keys, no URLs)."""
    return StandardResponse(success=True, data={"endpoints": [
        {"id": e.id, "name": e.name, "provider": e.provider, "model": e.model}
        for e in llm_store.list() if can_use(e, current_user)]})


@api_router.post("/llm/chat")
async def llm_chat(req: ChatRequest, current_user: User = Depends(get_current_user)):
    """One answer to the conversation, streamed as JSON lines: {"text": ...} answer parts, {"thinking": ...} parts
    of the model's reasoning, {"error": ...} ends it on failure ("token_limit": true when the endpoint's Max tokens
    has to be removed). Nothing is stored."""
    endpoint = llm_store.get(req.endpoint_id)
    if not endpoint or not can_use(endpoint, current_user):
        raise HTTPException(status_code=404, detail="LLM endpoint not found")
    messages = [m.model_dump() for m in req.messages]
    logger.info(f"User {current_user.username} asked LLM endpoint {endpoint.name} "
                f"({len(messages)} message(s), {sum(len(m['content']) for m in messages)} characters)")

    async def answer():
        try:
            async for kind, text in llm_client.stream_chat(endpoint, messages):
                yield json.dumps({kind: text}) + "\n"
        except llm_client.TokenLimitRejected as e:
            logger.warning(f"LLM endpoint {endpoint.name} failed: {e}")
            yield json.dumps({"error": str(e), "token_limit": True}) + "\n"
        except Exception as e:
            logger.warning(f"LLM endpoint {endpoint.name} failed: {e}")
            yield json.dumps({"error": str(e) or type(e).__name__}) + "\n"

    return StreamingResponse(answer(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def discover(connection: K8sConnectionConfig) -> Optional[dict]:
    """Discovered clusters of one connection (error text on failure). None for an in-cluster connection whose
    service account may not list the resources (it is only offered when it works)."""
    group = {"id": connection.id, "name": connection.name, "kind": connection.kind, "clusters": [], "error": None}
    try:
        group["clusters"] = await K8sDiscovery(connection).list_clusters()
    except Exception as e:
        if connection.kind == "in_cluster" and k8s_discovery.error_status(e)[0] in (401, 403):
            return None
        logger.warning(f"Kubernetes discovery failed for {connection.name}: {e}")
        group["error"] = _error_text(e)
    return group


@api_router.get("/k8s/elasticsearch", response_model=StandardResponse)
async def k8s_list(current_user: User = Depends(require_admin)):
    """ECK Elasticsearch resources of all namespaces, each resource once (by uid) with the connections that reach it;
    cluster_uuid is set for the ones already added. connections: status of each connection (found count or error)."""
    groups = [g for g in await asyncio.gather(*(discover(c) for c in k8s_connections() if not c.disabled)) if g]
    merged: Dict[Any, dict] = {}
    for group in groups:
        for c in group["clusters"]:
            key = c["uid"] or (group["id"], c["namespace"], c["name"])
            entry = merged.setdefault(key, {**c, "connections": []})
            entry["connections"].append({"id": group["id"], "name": group["name"]})
    added = k8s_added()
    for c in merged.values():
        c["cluster_uuid"] = added_uuid(added, c["uid"], [(x["id"], c["namespace"], c["name"]) for x in c["connections"]])
    return StandardResponse(success=True, data={
        "connections": [{"id": g["id"], "name": g["name"], "found": len(g["clusters"]), "error": g["error"]} for g in groups],
        "clusters": sorted(merged.values(), key=lambda c: (c["namespace"], c["name"])),
    })


@api_router.get("/k8s/{connection_id}/elasticsearch/{namespace}/{name}", response_model=StandardResponse)
async def k8s_get(connection_id: str, namespace: str, name: str, current_user: User = Depends(require_admin)):
    """One discovered cluster with its service URL and public CA, to prefill the add form."""
    try:
        return StandardResponse(success=True, data=await k8s_connection(connection_id).get_cluster(namespace, name))
    except Exception as e:
        return StandardResponse(success=False, error=_error_text(e))


async def k8s_config(connection_id: str, namespace: str, name: str, req: K8sClusterRequest) -> ClusterConfig:
    """Config from the add form. eck_api_key: the `elastic` user from the ECK secret (only to create the key)."""
    discovery = k8s_connection(connection_id)
    uid = (await discovery.get_cluster(namespace, name)).get("uid")
    if added_uuid(k8s_added(), uid, [(connection_id, namespace, name)]):
        raise ValueError(f"{namespace}/{name} is already added")
    if req.auth_type == "eck_api_key":
        password = await discovery.elastic_password(namespace, name)
        req = req.model_copy(update={"auth_type": "basic", "username": "elastic", "password": password, "api_key": None})
    config = build_config(req)
    config.k8s_connection, config.k8s_namespace, config.k8s_name, config.k8s_uid = connection_id, namespace, name, uid
    return config


@api_router.post("/k8s/{connection_id}/elasticsearch/{namespace}/{name}/test", response_model=StandardResponse)
async def k8s_test(connection_id: str, namespace: str, name: str, req: K8sClusterRequest,
                   current_user: User = Depends(require_admin)):
    """Test the add form settings (eck_api_key: with the `elastic` user; the key is created only when adding)."""
    try:
        cluster = await connect_new(await k8s_config(connection_id, namespace, name, req))
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        return StandardResponse(success=False, error=f"Connection failed: {_error_text(e)}")
    await cluster.close()
    return StandardResponse(
        success=True,
        message=f"Connected to {cluster.cluster_name} (version {cluster.version})",
        data={"cluster_uuid": cluster.cluster_uuid, "cluster_name": cluster.cluster_name, "version": cluster.version}
    )


@api_router.post("/k8s/{connection_id}/elasticsearch/{namespace}/{name}", response_model=StandardResponse)
async def k8s_add(connection_id: str, namespace: str, name: str, req: K8sClusterRequest,
                  current_user: User = Depends(require_admin)):
    """Add a discovered cluster. eck_api_key: create a read-only API key with the `elastic` user and store
    only the key (it is invalidated again when the cluster cannot be added with it)."""
    try:
        config = await k8s_config(connection_id, namespace, name, req)
        if req.auth_type == "eck_api_key":
            admin = init_cluster(config, HttpCluster)
            try:
                await admin.connect(timeout=CONNECT_TEST_TIMEOUT)
                if admin.cluster_uuid in active_clusters:
                    return StandardResponse(success=False, error=f"Cluster with UUID {admin.cluster_uuid} already configured")
                key = await create_api_key(admin)
                config = config.model_copy(update={"username": None, "password": None, "api_key": key["encoded"]})
                try:
                    new_cluster = await connect_new(config)
                except Exception:
                    with suppress(Exception):
                        await invalidate_api_key(admin, key["id"])
                    raise
            finally:
                await admin.close()
        else:
            new_cluster = await connect_new(config)
            if new_cluster.cluster_uuid in active_clusters:
                await new_cluster.close()
                return StandardResponse(success=False, error=f"Cluster with UUID {new_cluster.cluster_uuid} already configured")
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        logger.error(f"Adding {namespace}/{name} failed: {e}")
        return StandardResponse(success=False, error=f"Connection failed: {_error_text(e)}")
    return register_cluster(config, new_cluster, current_user)


@api_router.get("/clusters/{cluster_uuid}/config", response_model=StandardResponse)
async def get_cluster_config(cluster_uuid: str, current_user: User = Depends(require_admin)):
    """Stored connection settings for the edit form (without secrets)."""
    config = cluster_store.get(cluster_uuid)
    if not config:
        return StandardResponse(success=False, error="Cluster not found")
    return StandardResponse(success=True, data=public_config(config))


@api_router.put("/clusters/{cluster_uuid}", response_model=StandardResponse)
async def update_cluster(cluster_uuid: str, req: ClusterRequest, current_user: User = Depends(require_admin)):
    """Change connection settings. The new settings are tested and must reach the same cluster (uuid)."""
    existing = cluster_store.get(cluster_uuid)
    if not existing:
        return StandardResponse(success=False, error="Cluster not found")
    try:
        config = build_config(req, existing)
        new_cluster = await connect_new(config)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    except Exception as e:
        logger.error(f"Connection failed for {req.name}: {e}")
        return StandardResponse(success=False, error=f"Connection failed: {e}")

    if new_cluster.cluster_uuid != cluster_uuid:
        await new_cluster.close()
        return StandardResponse(
            success=False,
            error=f"The settings point to a different cluster ({new_cluster.cluster_name}, UUID {new_cluster.cluster_uuid})"
        )

    cluster_store.save(config)
    old = active_clusters.get(cluster_uuid)
    active_clusters[cluster_uuid] = new_cluster
    get_collector(cluster_uuid)  # polling continues with the new client
    if old:
        await old.close()
    logger.info(f"User {current_user.username} updated cluster {config.name}")
    return StandardResponse(success=True, message=f"Cluster {config.name} updated", data=public_config(config))


@api_router.get("/clusters/{cluster_uuid}/info", response_model=StandardResponse)
async def get_cluster_info(cluster_uuid: str, current_user: User = Depends(get_current_user)):
    """Get cluster info."""
    if cluster_uuid not in active_clusters:
        return StandardResponse(success=False, error="Cluster not found")

    try:
        cluster = active_clusters[cluster_uuid]
        info, health = await asyncio.gather(cluster.info(), cluster.health())
        return StandardResponse(success=True, data={**info, "health": health})
    except Exception as e:
        logger.error(f"Failed to get info for {cluster_uuid}: {e}")
        return StandardResponse(success=False, error=str(e))


@api_router.get("/clusters/{cluster_uuid}/nodes/stats", response_model=StandardResponse)
async def get_nodes_stats(
    cluster_uuid: str, 
    metric: Optional[str] = None,
    current_user: User = Depends(get_current_user)
):
    """Get nodes stats from Elasticsearch _nodes/stats endpoint."""
    if cluster_uuid not in active_clusters:
        return StandardResponse(success=False, error="Cluster not found")

    try:
        cluster = active_clusters[cluster_uuid]
        stats = await cluster.get_nodes_stats(metric=metric, timeout=NODES_TIMEOUT)
        return StandardResponse(success=True, data=stats)
    except Exception as e:
        logger.error(f"Failed to get nodes stats for {cluster_uuid}: {e}")
        return StandardResponse(success=False, error=str(e))


@api_router.get("/clusters/{cluster_uuid}/nodes/summary", response_model=StandardResponse)
async def get_nodes_summary(cluster_uuid: str, refresh: bool = False, current_user: User = Depends(get_current_user)):
    """Compact per-node summary + rates + totals for the node tiles / table, with cluster health (collected)."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    nodes, health = await asyncio.gather(collector.read("nodes", refresh), collector.read("health", refresh))
    if health.error:
        return StandardResponse(success=False, error=health.error)
    response = sample_response(collector, "nodes", nodes)
    if response.success:
        response.data["health"] = health.data
        # problems per node (watermarks from the advisor's cluster settings, if collected); copies, the sample stays as is
        flags = advisor.node_flags(nodes.data["nodes"], (collector.cached("advisor") or {}).get("settings"))
        response.data["nodes"] = [{**n, "flags": flags.get(n["id"], [])} for n in nodes.data["nodes"]]
    return response


@api_router.get("/clusters/{cluster_uuid}/nodes/pressure", response_model=StandardResponse)
async def get_nodes_pressure(cluster_uuid: str, refresh: bool = False, metrics: str = "", since: float = 0,
                             start: float = 0, end: float = 0, resolution: int = -1,
                             current_user: User = Depends(get_current_user)):
    """Indexing pressure + heap per node, totals per tier (`tiers`: nodes that index, `tiers_all`: all nodes)
    (collected), with the history of the requested `metrics` (comma separated: percent, rejections_rate,
    coordinating, primary, replica): see history_series."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.read("pressure", force=refresh)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    keys = [k for k in metrics.split(",") if k in pressure_summary.HISTORY_METRICS]
    history = await history_series(collector, collector.pressure_history, keys, since, start, end, resolution)
    return sample_response(collector, "pressure", Sample(data={**sample.data, "history": history},
                                                         collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/performance", response_model=StandardResponse)
async def get_performance(cluster_uuid: str, refresh: bool = False, metrics: str = "", since: float = 0,
                          start: float = 0, end: float = 0, resolution: int = -1,
                          node: Optional[str] = None, current_user: User = Depends(get_current_user)):
    """Performance metrics per node (collected; rates / latencies from the previous sample) and the history of the
    requested `metrics` (comma separated keys): see history_series. With `node` (id): only that node (node drawer)."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.read("performance", force=refresh)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    keys = [k for k in metrics.split(",") if k]
    history = await history_series(collector, collector.perf_history, keys, since, start, end, resolution, node)
    nodes = sample.data["nodes"]
    if node:
        nodes = {node: nodes[node]} if node in nodes else {}
    return sample_response(collector, "performance", Sample(
        data={**sample.data, "nodes": nodes, "keys": collector.perf_history.keys, "history": history},
        collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/shards", response_model=StandardResponse)
async def get_shards(cluster_uuid: str, refresh: bool = False, node: Optional[str] = None,
                     current_user: User = Depends(get_current_user)):
    """Shard counts per state / node / unassigned reason, the shards that are not started and active recoveries
    (collected). With `node` (name): the shards of that node instead."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.read("shards", force=refresh)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    data = node_shards(sample.data, node) if node else \
        {k: v for k, v in sample.data.items() if k not in ("by_node", "all")}
    return sample_response(collector, "shards", Sample(data=data, collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/shards/list", response_model=StandardResponse)
async def get_shard_list(cluster_uuid: str, refresh: bool = False, limit: int = Query(500, ge=1, le=10000),
                         search: str = "", state: str = "", node: str = "",
                         current_user: User = Depends(get_current_user)):
    """The largest `limit` shards whose index or node name contains `search`, filtered by `state` and
    `node` (name) (collected, same sample as /shards)."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.read("shards", force=refresh)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    data = shard_list(sample.data, limit, search, state, node)
    return sample_response(collector, "shards", Sample(data=data, collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/shards/explain", response_model=StandardResponse)
async def get_allocation_explain(cluster_uuid: str, index: str, shard: int = Query(..., ge=0), primary: bool = False,
                                 node: Optional[str] = None, current_user: User = Depends(get_current_user)):
    """Allocation explain of one shard copy, on demand: why it is unassigned, or for an assigned copy (`node`:
    the node holding it) whether it can stay / move. Nodes with the same decision and reasons are grouped."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.allocation_explain(index, shard, primary, node)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    return StandardResponse(success=True, data={**sample.data, "collected_at": sample.collected_at})


@api_router.get("/clusters/{cluster_uuid}/indices", response_model=StandardResponse)
async def get_indices(cluster_uuid: str, refresh: bool = False, limit: int = Query(500, ge=1, le=10000),
                      search: str = "", health: str = "", hide_system: bool = True, write_only: bool = False,
                      view: str = Query("flat", pattern="^(flat|streams)$"),
                      sort: str = Query("size", pattern="^(size|docs|index_rate|search_rate)$"),
                      rates: bool = False, current_user: User = Depends(get_current_user)):
    """Indices (collected): counts, and the first `limit` matching the filters by `sort`, one row per index
    (`view=flat`) or data streams with their backing indices (`view=streams`). With `rates`: indexing /
    search rates per index (one more collected data type, fetched only while asked for)."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample, stats = await asyncio.gather(
        collector.read("indices", force=refresh),
        collector.read("index_stats", force=refresh) if rates else asyncio.sleep(0, None))
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    if stats and stats.error:
        return StandardResponse(success=False, error=f"Index stats: {stats.error}")
    data = index_list(sample.data, stats.data["rates"] if stats else None, limit, search, health, hide_system,
                      write_only, view, sort)
    return sample_response(collector, "indices", Sample(data=data, collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/indices/{index}/detail", response_model=StandardResponse)
async def get_index_detail(cluster_uuid: str, index: str, current_user: User = Depends(get_current_user)):
    """One index, on demand: settings (key ones and all), aliases, ILM explain, its shards and data stream."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.index_detail(index)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    return StandardResponse(success=True, data={**sample.data, "collected_at": sample.collected_at})


@api_router.get("/clusters/{cluster_uuid}/advisor", response_model=StandardResponse)
async def get_advisor(cluster_uuid: str, refresh: bool = False, current_user: User = Depends(get_current_user)):
    """Health advisor: Elmo's checks over the collected node stats, health, shards, snapshots and advisor samples
    (health report, cluster settings, ILM explain, certificates, license, voting exclusions) and the health report
    indicators. `refresh` fetches the advisor sample again; the other samples are read as cached. Polling fields
    are the advisor's."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    names = ("nodes", "health", "shards", "advisor", "snapshots", "indices", "jobs")
    samples = dict(zip(names, await asyncio.gather(
        *(collector.read(n, force=refresh and n == "advisor") for n in names))))
    errors = {n: s.error for n, s in samples.items() if s.error}
    data = advisor.evaluate(*(samples[n].data for n in names[:4]), errors=errors, snapshots=samples["snapshots"].data,
                            indices=samples["indices"].data, jobs=samples["jobs"].data)
    collected_at = samples["advisor"].collected_at or max(s.collected_at for s in samples.values())
    data["snapshots_collected_at"] = samples["snapshots"].collected_at or None
    return sample_response(collector, "advisor", Sample(data=data, collected_at=collected_at))


@api_router.get("/clusters/{cluster_uuid}/advisor/health_details", response_model=StandardResponse)
async def get_health_details(cluster_uuid: str, current_user: User = Depends(get_current_user)):
    """Verbose health report (cause, action, docs link, affected resources) of the indicators that are not green,
    on demand."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.health_details()
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    return StandardResponse(success=True, data={**sample.data, "collected_at": sample.collected_at})


@api_router.get("/clusters/{cluster_uuid}/nodes/{node_id}/hot_threads", response_model=StandardResponse)
async def get_hot_threads(cluster_uuid: str, node_id: str, threads: int = Query(3, ge=1, le=20),
                          current_user: User = Depends(get_current_user)):
    """Hot threads of one node (plain text), captured on demand: busiest `threads` threads sampled over 500ms."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.hot_threads(node_id, threads)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    return StandardResponse(success=True, data={"text": sample.data, "collected_at": sample.collected_at})


@api_router.get("/clusters/{cluster_uuid}/hot_threads", response_model=StandardResponse)
async def get_hot_threads_nodes(cluster_uuid: str, nodes: str = "", threads: int = Query(3, ge=1, le=20),
                                current_user: User = Depends(get_current_user)):
    """Hot threads of several nodes (`nodes`: comma separated ids, empty = all), captured on demand, split per
    node: busy nodes first."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    ids = ",".join(sorted(n for n in nodes.split(",") if n.strip())) or "_all"
    sample = await collector.hot_threads(ids, threads)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    per_node = sorted(split_hot_threads(sample.data), key=lambda n: (not n["busy"], n["name"]))
    return StandardResponse(success=True, data={"nodes": per_node, "collected_at": sample.collected_at})


@api_router.get("/clusters/{cluster_uuid}/snapshots", response_model=StandardResponse)
async def get_snapshots(cluster_uuid: str, refresh: bool = False, current_user: User = Depends(get_current_user)):
    """SLM status and policies, repositories, running snapshots and the newest snapshots (collected, default every
    30 minutes); a part that could not be read is left out with its error in `errors`."""
    return await collected(cluster_uuid, "snapshots", refresh)


@api_router.get("/clusters/{cluster_uuid}/jobs", response_model=StandardResponse)
async def get_jobs(cluster_uuid: str, refresh: bool = False, current_user: User = Depends(get_current_user)):
    """Transforms, ML anomaly detection jobs with their datafeeds and CCR follower indices (collected, default every
    60 seconds), failed first; a part that could not be read is left out with its error in `errors`."""
    return await collected(cluster_uuid, "jobs", refresh)


@api_router.get("/clusters/{cluster_uuid}/ilm", response_model=StandardResponse)
async def get_ilm(cluster_uuid: str, refresh: bool = False, current_user: User = Depends(get_current_user)):
    """ILM-managed indices (problems first), policies and the operation mode, from the advisor sample (default
    every 5 minutes); polling fields are the advisor's."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.read("advisor", force=refresh)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    if not sample.data.get("ilm"):
        return StandardResponse(success=False, error=f"ILM explain not available: {sample.data['errors'].get('ilm', '-')}")
    return sample_response(collector, "advisor", Sample(data=sample.data["ilm"], collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/tasks", response_model=StandardResponse)
async def get_tasks(cluster_uuid: str, refresh: bool = False, limit: int = Query(100, ge=1, le=10000),
                    include: str = "", exclude: str = "", node: Optional[str] = None, hide_persistent: bool = False,
                    current_user: User = Depends(get_current_user)):
    """Top-level tasks, longest running first (`limit`), with their child tasks, filtered by actions (`include` /
    `exclude`: comma separated), node name and persistent tasks; counts per action / node over all top-level
    tasks (collected)."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.read("tasks", force=refresh)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    split = lambda v: [x for x in v.split(",") if x]  # noqa: E731
    data = task_list(sample.data, limit, split(include), split(exclude), node, hide_persistent)
    return sample_response(collector, "tasks", Sample(data=data, collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/pending_tasks", response_model=StandardResponse)
async def get_pending_tasks(cluster_uuid: str, refresh: bool = False, current_user: User = Depends(get_current_user)):
    """Cluster state changes waiting for the master: counts per priority and kind, the longest waiting
    (collected)."""
    return await collected(cluster_uuid, "pending_tasks", refresh)


@api_router.get("/clusters/{cluster_uuid}/settings", response_model=StandardResponse)
async def get_settings(cluster_uuid: str, refresh: bool = False, current_user: User = Depends(get_current_user)):
    """Cluster settings set through the API with their fallback values, and the node settings set explicitly,
    grouped with the values that differ between nodes (collected)."""
    return await collected(cluster_uuid, "settings", refresh)


@api_router.get("/clusters/{cluster_uuid}/ingest", response_model=StandardResponse)
async def get_ingest(cluster_uuid: str, refresh: bool = False, metrics: str = "", since: float = 0,
                     start: float = 0, end: float = 0, resolution: int = -1,
                     current_user: User = Depends(get_current_user)):
    """Ingest pipelines summed over the nodes, busiest first, and all docs ingested (collected), with the history of
    the requested `metrics` (comma separated: docs_rate, latency_ms, failed_rate; see history_series) of the
    pipelines that have run since their nodes started."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.read("ingest", force=refresh)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    keys = [k for k in metrics.split(",") if k in ingest_stats.HISTORY_METRICS]
    used = {p["name"] for p in sample.data["pipelines"] if p["count"] or p["current"]}
    history = await history_series(collector, collector.ingest_history, keys, since, start, end, resolution,
                                   only=None if end else used)
    data = {k: v for k, v in sample.data.items() if k != "by_pipeline"}
    return sample_response(collector, "ingest", Sample(data={**data, "history": history}, collected_at=sample.collected_at))


@api_router.get("/clusters/{cluster_uuid}/ingest/pipelines/{name:path}", response_model=StandardResponse)
async def get_pipeline_detail(cluster_uuid: str, name: str, current_user: User = Depends(get_current_user)):
    """One ingest pipeline, on demand: its processors summed over the nodes (since the nodes started) and its
    busiest nodes (from the collected ingest data)."""
    collector = get_collector(cluster_uuid)
    if not collector:
        return StandardResponse(success=False, error="Cluster not found")
    sample = await collector.pipeline_detail(name)
    if sample.error:
        return StandardResponse(success=False, error=sample.error)
    return StandardResponse(success=True, data={**sample.data, "collected_at": sample.collected_at})


class PollingUpdate(BaseModel):
    """Background polling changes: intervals (seconds, null = back to auto), on / off per data type and
    for the whole cluster (`all`). Missing = unchanged."""
    intervals: Dict[str, Optional[int]] = {}
    enabled: Dict[str, bool] = {}
    all: Optional[bool] = None


@api_router.get("/clusters/{cluster_uuid}/polling", response_model=StandardResponse)
async def get_polling(cluster_uuid: str, current_user: User = Depends(get_current_user)):
    """Background polling of a cluster: on / off (cluster, per data type), interval per data type in effect,
    the data types on auto (by shard count), the shard count, the defaults and the state of each data type
    (last fetch, duration, error)."""
    if not cluster_store.get(cluster_uuid):
        return StandardResponse(success=False, error="Cluster not found")
    return StandardResponse(success=True, data=polling_data(cluster_uuid))


@api_router.put("/clusters/{cluster_uuid}/polling", response_model=StandardResponse)
async def set_polling(cluster_uuid: str, update: PollingUpdate, current_user: User = Depends(require_admin)):
    """Change the background polling of a cluster (admin; applies to everyone)."""
    if not cluster_store.get(cluster_uuid):
        return StandardResponse(success=False, error="Cluster not found")
    try:
        # validate both before storing either
        for key in list(update.intervals) + list(update.enabled):
            if key not in DEFAULT_INTERVALS:
                raise ValueError(f"Unknown data type: {key}")
        if update.intervals:
            poll_store.set(cluster_uuid, update.intervals)
        if update.enabled or update.all is not None:
            poll_store.set_enabled(cluster_uuid, update.all, update.enabled)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    logger.info(f"User {current_user.username} changed polling of {cluster_uuid}: {update.model_dump(exclude_defaults=True)}")
    return StandardResponse(success=True, data=polling_data(cluster_uuid))


def polling_data(cluster_uuid: str) -> Dict[str, Any]:
    stored = poll_store.get(cluster_uuid)
    enabled = poll_store.get_enabled(cluster_uuid)
    collector = get_collector(cluster_uuid)
    shard_count = collector.shard_count if collector else None
    return {
        "all": enabled["all"],
        "enabled": enabled["types"],
        "intervals": {k: auto_interval(shard_count) if v is None else v for k, v in stored.items()},
        "auto": sorted(k for k, v in stored.items() if v is None),
        "auto_types": sorted(AUTO_TYPES),
        "shard_count": shard_count,
        "defaults": DEFAULT_INTERVALS,
        "min_interval": MIN_INTERVAL,
        "max_interval": MAX_INTERVAL,
        "status": collector.status() if collector else {},
    }


@api_router.get("/ldap/settings", response_model=StandardResponse)
async def get_ldap_settings(current_user: User = Depends(require_admin)):
    """LDAP settings for Settings > LDAP (admin): never the bind password; the fields set by environment variables."""
    return StandardResponse(success=True, data=await asyncio.to_thread(ldap_store.public))


@api_router.put("/ldap/settings", response_model=StandardResponse)
async def set_ldap_settings(req: LdapSettingsRequest, current_user: User = Depends(require_admin)):
    """Save the LDAP settings (admin); new logins use them at once. Local users always keep working."""
    try:
        await asyncio.to_thread(ldap_store.save, req)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    logger.info(f"User {current_user.username} changed the LDAP settings (enabled: {req.enabled})")
    return StandardResponse(success=True, message="LDAP settings saved", data=await asyncio.to_thread(ldap_store.public))


@api_router.post("/ldap/test", response_model=StandardResponse)
async def test_ldap_connection(req: LdapSettingsRequest, current_user: User = Depends(require_admin)):
    """Connection test with the page values, not saved (admin): bind and read the user / group base."""
    try:
        settings = await asyncio.to_thread(ldap_store.for_test, req)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    ok, message = await asyncio.to_thread(ldap_settings.test_connection, settings)
    return StandardResponse(success=True, message=message) if ok else StandardResponse(success=False, error=message)


@api_router.post("/ldap/test-user", response_model=StandardResponse)
async def test_ldap_user(req: LdapTestUserRequest, current_user: User = Depends(require_admin)):
    """Log a user in with the page values, not saved (admin): the groups found and the roles they give."""
    try:
        settings = await asyncio.to_thread(ldap_store.for_test, req)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    auth = LDAPAuthenticator(settings)
    user, reason = await asyncio.to_thread(auth.lookup, req.username, req.password)
    if not user:
        return StandardResponse(success=False, error=reason)
    roles = auth.roles(user)
    return StandardResponse(
        success=True,
        message=f"Roles: {', '.join(roles)}" if roles else "In no admin or viewer group: this user can't log in",
        data={"dn": user.dn, "name": user.name, "email": user.email, "groups": user.groups, "group_dns": user.group_dns,
              "roles": roles})


@api_router.get("/history/settings", response_model=StandardResponse)
async def get_history_settings(current_user: User = Depends(require_admin)):
    """History settings (admin): the defaults for new clusters, per cluster the settings and the rows / bytes
    stored per resolution, the size of the history file and the limits (hours)."""
    usage = await asyncio.to_thread(history_store.usage)
    clusters = [{
        "cluster_uuid": cfg.cluster_uuid, "name": cfg.name, "settings": history_settings_store.get(cfg.cluster_uuid),
        "usage": usage["clusters"].get(cfg.cluster_uuid, {}),
    } for cfg in cluster_store.list() if cfg.cluster_uuid]
    return StandardResponse(success=True, data={
        "defaults": history_settings_store.get(history_settings.DEFAULTS), "clusters": clusters,
        "file_bytes": usage["file_bytes"], "limits": history_settings.LIMITS,
    })


@api_router.put("/history/settings/{cluster_uuid}", response_model=StandardResponse)
async def set_history_settings(cluster_uuid: str, values: Dict[str, Any], current_user: User = Depends(require_admin)):
    """Change the history settings of a cluster, or the defaults for new clusters ("*") (admin). Compression applies
    to the rows written from now on; shorter hours delete the older rows within a minute."""
    if cluster_uuid != history_settings.DEFAULTS and not cluster_store.get(cluster_uuid):
        return StandardResponse(success=False, error="Cluster not found")
    try:
        settings = history_settings_store.set(cluster_uuid, values)
    except ValueError as e:
        return StandardResponse(success=False, error=str(e))
    logger.info(f"User {current_user.username} changed the history settings of {cluster_uuid}: {values}")
    return StandardResponse(success=True, data=settings)


@api_router.get("/clusters/{cluster_uuid}/history", response_model=StandardResponse)
async def get_history_range(cluster_uuid: str, current_user: User = Depends(get_current_user)):
    """How far back each resolution of the cluster's history goes (seconds), for the charts' range picker."""
    if not cluster_store.get(cluster_uuid):
        return StandardResponse(success=False, error="Cluster not found")
    settings = history_settings_store.get(cluster_uuid)
    return StandardResponse(success=True, data={"retention": retention(settings), "settings": settings})


@api_router.get("/clusters/{cluster_uuid}/nodes/jvm", response_model=StandardResponse)
async def get_nodes_jvm(cluster_uuid: str, current_user: User = Depends(get_current_user)):
    """Get nodes JVM info for static details like compressed pointers."""
    if cluster_uuid not in active_clusters:
        return StandardResponse(success=False, error="Cluster not found")

    try:
        cluster = active_clusters[cluster_uuid]
        data = await cluster.get_nodes_jvm()
        return StandardResponse(success=True, data=data)
    except Exception as e:
        logger.error(f"Failed to get JVM info for {cluster_uuid}: {e}")
        return StandardResponse(success=False, error=str(e))


@api_router.get("/clusters/{cluster_uuid}/health", response_model=StandardResponse)
async def get_cluster_health_endpoint(cluster_uuid: str, refresh: bool = False,
                                      current_user: User = Depends(get_current_user)):
    """Cluster health from _cluster/health (collected)."""
    return await collected(cluster_uuid, "health", refresh)


@api_router.delete("/clusters/{cluster_uuid}", response_model=StandardResponse)
async def delete_cluster_enpoint(cluster_uuid: str, current_user: User = Depends(require_admin)):
    """Remove a cluster configuration."""
    if cluster_uuid not in active_clusters:
        return StandardResponse(success=False, error="Cluster not found")

    config = cluster_store.get(cluster_uuid)
    cluster = active_clusters.pop(cluster_uuid)
    stop_collector(cluster_uuid)
    await cluster.close()

    cluster_store.delete(cluster_uuid)
    poll_store.delete(cluster_uuid)
    history_settings_store.delete(cluster_uuid)
    history_store.delete_cluster(cluster_uuid)

    logger.info(f"User {current_user.username} deleted cluster {cluster_uuid}")
    warning = await revoke_eck_api_key(config) if config else None
    return StandardResponse(success=True, message="Cluster removed", data={"warning": warning})


async def revoke_eck_api_key(config: ClusterConfig) -> Optional[str]:
    """Cancel the read-only API key Elmo created for a cluster added from the ECK discovery (with the `elastic`
    user from the ECK secret). Keys an admin entered are left alone. Returns a warning when it could not be cancelled."""
    key_id = api_key_id(config.api_key) if config.k8s_name and config.api_key else None
    if not key_id:
        return None
    try:
        password = await k8s_connection(config.k8s_connection).elastic_password(config.k8s_namespace, config.k8s_name)
        admin =init_cluster(config.model_copy(update={"username": "elastic", "password": password, "api_key": None}), HttpCluster)
        try:
            if await is_elmo_api_key(admin, key_id):
                await invalidate_api_key(admin, key_id)
                logger.info(f"Cancelled the API key {key_id} of {config.k8s_namespace}/{config.k8s_name}")
        finally:
            await admin.close()
    except Exception as e:
        logger.warning(f"Could not cancel the API key {key_id} of {config.k8s_namespace}/{config.k8s_name}: {e}")
        return f"The API key {API_KEY_NAME} (id {key_id}) could not be cancelled in Elasticsearch: {_error_text(e)}"
    return None

# Register the API Router
app.include_router(api_router)

# Define the path to the compiled UI (we will copy it here in Docker)
ui_path = "ui"

if os.path.exists(ui_path):
    # Mount the UI build to serve static assets (js, css, etc.)
    app.mount("/", StaticFiles(directory=ui_path, html=True), name="ui")

    # Catch-all route for SPA (Single Page Application) support
    # This allows refreshing pages like /clusters without getting a 404
    @app.exception_handler(404)
    async def not_found_handler(request, exc):
        if request.url.path.startswith("/api"):
            return JSONResponse({"error": "API endpoint not found"}, status_code=404)
        return FileResponse(f"{ui_path}/index.html")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)
