from pydantic import BaseModel, Field
from typing import Optional, List, Any, Literal

# --- Cluster Models ---
PEM_MAX_LENGTH = 65536

class ClusterConfig(BaseModel):
    """Stored cluster connection config (contains secrets, never returned to the UI)."""
    cluster_uuid: Optional[str] = None
    name: Optional[str] = None
    url: str
    username: Optional[str] = None
    password: Optional[str] = None
    api_key: Optional[str] = None
    verify_certs: bool = True
    ca_cert: Optional[str] = None       # PEM, custom CA(s) to verify the cluster certificate
    client_cert: Optional[str] = None   # PEM, mTLS client certificate
    client_key: Optional[str] = None    # PEM, mTLS client key (secret)
    k8s_namespace: Optional[str] = None  # added from the Kubernetes (ECK) discovery
    k8s_name: Optional[str] = None

class ClusterRequest(BaseModel):
    """Add / edit / test a cluster from the UI.
    On edit, empty password / api_key / client_key keep the stored value."""
    name: Optional[str] = Field(None, max_length=200)
    url: str = Field(max_length=2000)
    auth_type: Optional[Literal["none", "basic", "api_key"]] = None  # None: derived from the given fields
    username: Optional[str] = Field(None, max_length=500)
    password: Optional[str] = Field(None, max_length=2000)
    api_key: Optional[str] = Field(None, max_length=2000)
    verify_certs: bool = True
    ca_cert: Optional[str] = Field(None, max_length=PEM_MAX_LENGTH)
    client_cert: Optional[str] = Field(None, max_length=PEM_MAX_LENGTH)
    client_key: Optional[str] = Field(None, max_length=PEM_MAX_LENGTH)
    cluster_uuid: Optional[str] = None  # test only: existing cluster whose stored secrets are used

class K8sClusterRequest(ClusterRequest):
    """Add / test a cluster found by the Kubernetes (ECK) discovery.
    eck_api_key: Elmo creates a read-only API key with the `elastic` user from the ECK secret and stores only the key."""
    auth_type: Optional[Literal["none", "basic", "api_key", "eck_api_key"]] = "eck_api_key"

# --- User Models ---
class User(BaseModel):
    username: str
    name: Optional[str] = None
    email: Optional[str] = None
    groups: List[str] = []
    disabled: bool = False
    must_change_password: bool = False
    roles: List[str] = []          # "admin" and/or "viewer"
    source: str = "local"          # "local" or "ldap"

class UserInDB(User):
    password_hash: str

class UserCreate(BaseModel):
    username: str
    password: str
    name: Optional[str] = None
    email: Optional[str] = None
    groups: List[str] = []

class LoginRequest(BaseModel):
    username: str
    password: str

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

class LoginResponse(BaseModel):
    success: bool
    user: Optional[User] = None
    token: Optional[str] = None
    error: Optional[str] = None

# --- Standard Response ---
class StandardResponse(BaseModel):
    success: bool
    message: Optional[str] = None
    data: Optional[Any] = None
    error: Optional[str] = None