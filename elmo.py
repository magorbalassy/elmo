# API to serve data from Elasticsearch clusters to an Angular UI, using FastAPI and async calls.
# Can store and reload Elastic cluster connection config items.
# Logger defined here but the elastic_cluster.py should use it as well

# Configure logging example
# logging.basicConfig(
#     level=logging.INFO,
#     format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s'
# )
# logger = logging.getLogger(__name__)

import logging
import json
import os
from typing import Dict, List
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from elastic_cluster import ElasticCluster
from models import ClusterConfig, StandardResponse, LoginRequest, LoginResponse, User
from local_auth import LocalAuth, generate_token

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s'
)
logger = logging.getLogger(__name__)

CONFIG_FILE = "cluster_configs.json"

# --- Global State ---
active_clusters: Dict[str, ElasticCluster] = {}
active_sessions: Dict[str, User] = {}  # token -> User
local_auth = LocalAuth()

# --- Helpers ---
def load_configs() -> List[ClusterConfig]:
    if not os.path.exists(CONFIG_FILE):
        return []
    try:
        with open(CONFIG_FILE, 'r') as f:
            data = json.load(f)
            return [ClusterConfig(**item) for item in data]
    except Exception as e:
        logger.error(f"Failed to load configs: {e}")
        return []

def save_config(config: ClusterConfig):
    configs = load_configs()
    configs = [c for c in configs if c.cluster_uuid != config.cluster_uuid]
    configs.append(config)
    with open(CONFIG_FILE, 'w') as f:
        json.dump([c.model_dump() for c in configs], f, indent=2)

def init_cluster(config: ClusterConfig) -> ElasticCluster:
    logger.info(f"Initializing cluster: {config.name} at {config.url}")
    return ElasticCluster(
        url=config.url,
        username=config.username,
        password=config.password,
        api_key=config.api_key,
        verify_certs=config.verify_certs
    )

def get_current_user(token: str) -> User:
    """Validate session token and return user."""
    if token not in active_sessions:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return active_sessions[token]

# --- Lifecycle ---
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Load configs and connect
    if not os.path.exists(CONFIG_FILE):
        logger.warning(f"Config file '{CONFIG_FILE}' not found. Starting with 0 clusters.")
        configs = []
    else:
        configs = load_configs()
        logger.info(f"Loading {len(configs)} clusters from {CONFIG_FILE}")

    for cfg in configs:
        try:
            cluster = init_cluster(cfg)
            if cfg.cluster_uuid:
                active_clusters[cfg.cluster_uuid] = cluster
            else:
                logger.warning(f"Cluster {cfg.name} has no UUID, skipping")
        except Exception as e:
            logger.error(f"Could not initialize cluster {cfg.name}: {e}")

    yield
    # Shutdown
    active_clusters.clear()
    active_sessions.clear()


app = FastAPI(lifespan=lifespan, title="Elmo API")


# Global exception handlers for StandardResponse format
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    # Convert pydantic errors to JSON-serializable format
    errors = []
    for error in exc.errors():
        errors.append({
            "loc": list(error.get("loc", [])),
            "msg": error.get("msg", ""),
            "type": error.get("type", "")
        })

    return JSONResponse(
        status_code=422,
        content={
            "success": False,
            "error": "Validation error",
            "data": {"details": errors}
        }
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc):
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "error": exc.detail
        }
    )


# Allow CORS for Angular dev server
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:4200"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Auth Endpoints ---
@app.post("/login", response_model=LoginResponse)
async def login(request: LoginRequest):
    """Authenticate user and return session token."""
    user = local_auth.authenticate(request.username, request.password)
    if not user:
        return LoginResponse(success=False, error="Invalid username or password")
    
    token = generate_token()
    active_sessions[token] = user
    logger.info(f"User {user.username} logged in")
    
    return LoginResponse(success=True, user=user, token=token)


@app.post("/logout", response_model=StandardResponse)
async def logout(token: str):
    """Logout and invalidate session."""
    if token in active_sessions:
        user = active_sessions.pop(token)
        logger.info(f"User {user.username} logged out")
    return StandardResponse(success=True, message="Logged out")


@app.get("/me", response_model=StandardResponse)
async def get_me(token: str):
    """Get current user info."""
    try:
        user = get_current_user(token)
        return StandardResponse(success=True, data=user.model_dump())
    except HTTPException as e:
        return StandardResponse(success=False, error=e.detail)


# --- Cluster Endpoints ---
@app.get("/clusters", response_model=StandardResponse)
async def list_clusters():
    """Return list of configured clusters and their status."""
    results = []
    configs = load_configs()

    for cluster_uuid, cluster in active_clusters.items():
        cfg = next((c for c in configs if c.cluster_uuid == cluster_uuid), None)
        name = cfg.name if cfg else "Unknown"

        try:
            ver, _ = cluster.get_version()
            results.append({
                "cluster_uuid": cluster_uuid,
                "name": name,
                "url": cluster.url,
                "version": ver,
                "cluster_name": cluster.cluster_name,
                "status": "connected"
            })
        except Exception as e:
            results.append({
                "cluster_uuid": cluster_uuid,
                "name": name,
                "url": cluster.url,
                "status": "error",
                "error": str(e)
            })

    return StandardResponse(
        success=True,
        data={"config_exists": os.path.exists(CONFIG_FILE), "clusters": results}
    )


@app.post("/clusters", response_model=StandardResponse)
async def add_cluster(config: ClusterConfig):
    """Add and persist a new cluster configuration."""
    try:
        logger.info(f"Testing connection to {config.name}...")
        new_cluster = init_cluster(config)
        info = new_cluster.info()
        cluster_uuid = info.get("cluster_uuid")

        if not cluster_uuid:
            return StandardResponse(success=False, error="Could not retrieve cluster_uuid from Elasticsearch")

        if cluster_uuid in active_clusters:
            return StandardResponse(success=False, error=f"Cluster with UUID {cluster_uuid} already configured")

        config.cluster_uuid = cluster_uuid

    except Exception as e:
        logger.error(f"Connection failed for {config.name}: {e}")
        return StandardResponse(success=False, error=f"Connection failed: {str(e)}")

    save_config(config)
    active_clusters[cluster_uuid] = new_cluster
    return StandardResponse(
        success=True,
        message=f"Cluster {config.name} added successfully",
        data={"cluster_uuid": cluster_uuid, "name": config.name, "cluster_name": info.get("cluster_name")}
    )


@app.get("/clusters/{cluster_uuid}/info", response_model=StandardResponse)
async def get_cluster_info(cluster_uuid: str):
    if cluster_uuid not in active_clusters:
        return StandardResponse(success=False, error="Cluster not found")

    try:
        info = active_clusters[cluster_uuid].info()
        return StandardResponse(success=True, data=info)
    except Exception as e:
        logger.error(f"Failed to get info for {cluster_uuid}: {e}")
        return StandardResponse(success=False, error=str(e))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)
