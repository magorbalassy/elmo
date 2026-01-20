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
from typing import Dict, Optional, List, Any
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Body
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from elastic_cluster import ElasticCluster

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(funcName)s:%(lineno)d - %(message)s'
)
logger = logging.getLogger(__name__)

CONFIG_FILE = "cluster_configs.json"

# --- Data Models ---
class ClusterConfig(BaseModel):
    cluster_uuid: Optional[str] = None  # Set after successful connection
    name: Optional[str] = None
    url: str
    username: Optional[str] = None
    password: Optional[str] = None
    api_key: Optional[str] = None
    verify_certs: bool = True

class StandardResponse(BaseModel):
    success: bool
    message: Optional[str] = None
    data: Optional[Any] = None
    error: Optional[str] = None

# --- Global State ---
# Map cluster_uuid -> ElasticCluster instance
active_clusters: Dict[str, ElasticCluster] = {}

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
    # Remove existing if cluster_uuid matches (update)
    configs = [c for c in configs if c.cluster_uuid != config.cluster_uuid]
    configs.append(config)
    with open(CONFIG_FILE, 'w') as f:
        json.dump([c.dict() for c in configs], f, indent=2)

def init_cluster(config: ClusterConfig) -> ElasticCluster:
    logger.info(f"Initializing cluster: {config.name} at {config.url}")
    return ElasticCluster(
        url=config.url,
        username=config.username,
        password=config.password,
        api_key=config.api_key,
        verify_certs=config.verify_certs
    )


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

@app.get("/clusters", response_model=StandardResponse)
async def list_clusters():
    """Return list of configured clusters and their status for the UI."""
    results = []
    configs = load_configs()

    for cluster_uuid, cluster in active_clusters.items():
        # Find matching config for name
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
        data={
            "config_exists": os.path.exists(CONFIG_FILE),
            "clusters": results
        }
    )


@app.post("/clusters", response_model=StandardResponse)
async def add_cluster(config: ClusterConfig):
    """Add and persist a new cluster configuration."""
    try:
        logger.info(f"Testing connection to {config.name}...")
        new_cluster = init_cluster(config)

        # Get cluster info to extract UUID
        info = new_cluster.info()
        cluster_uuid = info.get("cluster_uuid")

        if not cluster_uuid:
            return StandardResponse(
                success=False,
                error="Could not retrieve cluster_uuid from Elasticsearch"

            )

        # Check if cluster already exists
        if cluster_uuid in active_clusters:
            return StandardResponse(
                success=False,
                error=f"Cluster with UUID {cluster_uuid} already configured"

            )

        # Update config with UUID
        config.cluster_uuid = cluster_uuid

    except Exception as e:
        logger.error(f"Connection failed for {config.name}: {e}")
        return StandardResponse(
            success=False,
            error=f"Connection failed: {str(e)}"
        )

    save_config(config)
    active_clusters[cluster_uuid] = new_cluster
    return StandardResponse(
        success=True,
        message=f"Cluster {config.name} added successfully",
        data={
            "cluster_uuid": cluster_uuid,
            "name": config.name,
            "cluster_name": info.get("cluster_name")
        }
    )


@app.get("/clusters/{cluster_uuid}/info", response_model=StandardResponse)
async def get_cluster_info(cluster_uuid: str):
    if cluster_uuid not in active_clusters:
        return StandardResponse(
            success=False,
            error="Cluster not found"
        )

    try:
        info = active_clusters[cluster_uuid].info()
        return StandardResponse(
            success=True,
            data=info
        )
    except Exception as e:
        logger.error(f"Failed to get info for {cluster_uuid}: {e}")
        return StandardResponse(
            success=False,
            error=str(e)
        )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, reload=True)
