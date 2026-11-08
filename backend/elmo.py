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
import logging
import os
from typing import Dict, Optional, Tuple
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRouter # Add import

from config import CORS_ORIGINS, LDAP
from elastic_cluster import ElasticCluster
from ldap import LDAPAuthenticator
from models import ClusterConfig, StandardResponse, LoginRequest, LoginResponse, User, ChangePasswordRequest
from database import init_db
from local_auth import LocalAuth
from session_store import SessionStore
from cluster_store import ClusterStore

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s'
)
logger = logging.getLogger(__name__)

# Short timeout for startup connect and the clusters overview, so one unreachable cluster does not slow them down
LIST_HEALTH_TIMEOUT = 5

# --- Global State ---
init_db()  # create/upgrade schema before the stores are used
active_clusters: Dict[str, ElasticCluster] = {}
local_auth = LocalAuth()
session_store = SessionStore()
cluster_store = ClusterStore()
ldap_auth = LDAPAuthenticator(LDAP) if LDAP else None
if ldap_auth:
    logger.info(f"LDAP authentication enabled: {LDAP.url}")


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


def ldap_login(username: str, password: str) -> Tuple[Optional[User], Optional[str]]:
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
def init_cluster(config: ClusterConfig) -> ElasticCluster:
    """Create the cluster client (no network call)."""
    logger.info(f"Initializing cluster: {config.name} at {config.url}")
    return ElasticCluster(
        url=config.url,
        username=config.username,
        password=config.password,
        api_key=config.api_key,
        verify_certs=config.verify_certs
    )


async def try_connect(name: Optional[str], cluster: ElasticCluster) -> None:
    """Fetch cluster info; unreachable clusters stay registered and are retried later."""
    try:
        await cluster.connect(timeout=LIST_HEALTH_TIMEOUT)
    except Exception as e:
        logger.warning(f"Could not connect to cluster {name} at {cluster.url}: {e}")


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

    # Connect to all clusters in parallel
    names = {c.cluster_uuid: c.name for c in configs}
    await asyncio.gather(*(try_connect(names.get(uuid), cl) for uuid, cl in active_clusters.items()))

    yield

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
    if not user and ldap_auth and not local_auth.get_user(credentials.username):
        user, error = await asyncio.to_thread(ldap_login, credentials.username, credentials.password)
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
    """Return list of configured clusters and their status."""
    names = {c.cluster_uuid: c.name for c in cluster_store.list()}

    async def cluster_status(cluster_uuid: str, cluster: ElasticCluster) -> dict:
        name = names.get(cluster_uuid) or "Unknown"

        try:
            # Clusters that were unreachable at startup get their info fetched now
            if cluster.version is None:
                await cluster.connect(timeout=LIST_HEALTH_TIMEOUT)
            health_info = await cluster.health(timeout=LIST_HEALTH_TIMEOUT)
            health = health_info.get("status", "unknown")
            ver, _ = cluster.get_version()

            return {
                "cluster_uuid": cluster_uuid,
                "name": name,
                "url": cluster.url,
                "version": ver,
                "cluster_name": cluster.cluster_name,
                "status": "connected",
                "health": health
            }
        except Exception as e:
            return {
                "cluster_uuid": cluster_uuid,
                "name": name,
                "url": cluster.url,
                "status": "error",
                "error": str(e)
            }

    # Query all clusters in parallel
    results = await asyncio.gather(*(cluster_status(uuid, cl) for uuid, cl in active_clusters.items()))

    return StandardResponse(
        success=True,
        data={"clusters": results}
    )


@api_router.post("/clusters", response_model=StandardResponse)
async def add_cluster(config: ClusterConfig, current_user: User = Depends(require_admin)):
    """Add and persist a new cluster configuration."""
    new_cluster = None
    try:
        logger.info(f"Testing connection to {config.name}...")
        new_cluster = init_cluster(config)
        await new_cluster.connect()
        cluster_uuid = new_cluster.cluster_uuid

        if not cluster_uuid:
            await new_cluster.close()
            return StandardResponse(success=False, error="Could not retrieve cluster_uuid from Elasticsearch")

        if cluster_uuid in active_clusters:
            await new_cluster.close()
            return StandardResponse(success=False, error=f"Cluster with UUID {cluster_uuid} already configured")

        config.cluster_uuid = cluster_uuid

    except Exception as e:
        logger.error(f"Connection failed for {config.name}: {e}")
        if new_cluster:
            await new_cluster.close()
        return StandardResponse(success=False, error=f"Connection failed: {str(e)}")

    cluster_store.save(config)
    active_clusters[cluster_uuid] = new_cluster
    logger.info(f"User {current_user.username} added cluster {config.name}")
    return StandardResponse(
        success=True,
        message=f"Cluster {config.name} added successfully",
        data={"cluster_uuid": cluster_uuid, "name": config.name, "cluster_name": new_cluster.cluster_name}
    )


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
        stats = await cluster.get_nodes_stats(metric=metric)
        return StandardResponse(success=True, data=stats)
    except Exception as e:
        logger.error(f"Failed to get nodes stats for {cluster_uuid}: {e}")
        return StandardResponse(success=False, error=str(e))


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
async def get_cluster_health_endpoint(cluster_uuid: str, current_user: User = Depends(get_current_user)):
    """Get cluster health from _cluster/health."""
    if cluster_uuid not in active_clusters:
        return StandardResponse(success=False, error="Cluster not found")

    try:
        cluster = active_clusters[cluster_uuid]
        # Uses existing .health() method from ElasticCluster class
        health = await cluster.health()
        return StandardResponse(success=True, data=health)
    except Exception as e:
        logger.error(f"Failed to get health for {cluster_uuid}: {e}")
        return StandardResponse(success=False, error=str(e))


@api_router.delete("/clusters/{cluster_uuid}", response_model=StandardResponse)
async def delete_cluster_enpoint(cluster_uuid: str, current_user: User = Depends(require_admin)):
    """Remove a cluster configuration."""
    if cluster_uuid not in active_clusters:
        return StandardResponse(success=False, error="Cluster not found")

    cluster = active_clusters.pop(cluster_uuid)
    await cluster.close()

    cluster_store.delete(cluster_uuid)

    logger.info(f"User {current_user.username} deleted cluster {cluster_uuid}")
    return StandardResponse(success=True, message="Cluster removed")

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
