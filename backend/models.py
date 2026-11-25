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
    k8s_connection: Optional[str] = None  # added from the Kubernetes (ECK) discovery: connection id,
    k8s_namespace: Optional[str] = None   # namespace and name of the Elasticsearch resource
    k8s_name: Optional[str] = None
    k8s_uid: Optional[str] = None         # uid of the Elasticsearch resource (same resource through any connection)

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

class K8sConnectionConfig(BaseModel):
    """Kubernetes connection for the ECK discovery (contains secrets, never returned to the UI).
    kind: token (API server URL + token + CA), kubeconfig (uploaded, one context),
    env (kubeconfig file from ELMO_KUBECONFIG, not editable), in_cluster (the pod's service account, not editable)."""
    id: str
    name: str
    kind: Literal["token", "kubeconfig", "env", "in_cluster"]
    server: Optional[str] = None
    token: Optional[str] = None
    ca_cert: Optional[str] = None
    verify: bool = True
    kubeconfig: Optional[str] = None  # YAML
    context: Optional[str] = None
    disabled: bool = False            # in_cluster only

class K8sConnectionRequest(BaseModel):
    """Add / edit / test a Kubernetes connection. On edit, empty token / kubeconfig keep the stored value."""
    name: str = Field(max_length=200)
    kind: Literal["token", "kubeconfig"]
    server: Optional[str] = Field(None, max_length=2000)
    token: Optional[str] = Field(None, max_length=PEM_MAX_LENGTH)
    ca_cert: Optional[str] = Field(None, max_length=PEM_MAX_LENGTH)
    verify: bool = True
    kubeconfig: Optional[str] = Field(None, max_length=1048576)
    context: Optional[str] = Field(None, max_length=500)
    id: Optional[str] = None  # test only: existing connection whose stored secrets are used

class KubeconfigRequest(BaseModel):
    kubeconfig: str = Field(max_length=1048576)

class K8sClusterRequest(ClusterRequest):
    """Add / test a cluster found by the Kubernetes (ECK) discovery.
    eck_api_key: Elmo creates a read-only API key with the `elastic` user from the ECK secret and stores only the key."""
    auth_type: Optional[Literal["none", "basic", "api_key", "eck_api_key"]] = "eck_api_key"

# --- LLM (AI) endpoints ---
class LlmEndpointConfig(BaseModel):
    """LLM endpoint for "Ask AI" (contains the API key, never returned to the UI).
    provider: openai (any OpenAI-compatible chat completions API: OpenAI, Azure, Ollama, vLLM, LM Studio, LiteLLM...)
    or anthropic (Anthropic Messages API)."""
    id: str
    name: str
    provider: Literal["openai", "anthropic"]
    base_url: str
    model: str
    api_key: Optional[str] = None
    max_tokens: Optional[int] = None   # per answer; None = provider default (Anthropic requires one: 4096)
    viewers: bool = True               # usable by viewers too (admins always)
    verify_certs: bool = True

class LlmEndpointRequest(BaseModel):
    """Add / edit / test an LLM endpoint. On edit, an empty api_key keeps the stored one."""
    name: str = Field(max_length=200)
    provider: Literal["openai", "anthropic"]
    base_url: str = Field(max_length=2000)
    model: str = Field(max_length=200)
    api_key: Optional[str] = Field(None, max_length=10000)
    max_tokens: Optional[int] = Field(None, ge=1, le=200000)
    viewers: bool = True
    verify_certs: bool = True
    id: Optional[str] = None  # test only: existing endpoint whose stored key is used

# --- LDAP settings (Settings > LDAP) ---
class LdapSettingsRequest(BaseModel):
    """Save / test the LDAP settings. An empty bind_password keeps the stored one; fields set by environment
    variables are ignored (the environment wins)."""
    enabled: bool = False
    url: str = Field("", max_length=2000)
    bind_dn: str = Field("", max_length=2000)
    bind_password: Optional[str] = Field(None, max_length=2000)
    user_base: str = Field("", max_length=2000)
    user_filter: str = Field("", max_length=2000)
    group_base: str = Field("", max_length=2000)
    group_filter: str = Field("", max_length=2000)
    group_name_attr: str = Field("", max_length=200)
    admin_groups: List[str] = Field([], max_length=200)
    viewer_groups: List[str] = Field([], max_length=200)
    ca_cert: str = Field("", max_length=PEM_MAX_LENGTH)
    verify: bool = True
    timeout: int = Field(10, ge=1, le=120)

class LdapTestUserRequest(LdapSettingsRequest):
    """Log a user in with the given (not yet saved) settings and show the groups and roles found."""
    username: str = Field(max_length=500)
    password: str = Field(max_length=2000)

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=500000)

class ChatRequest(BaseModel):
    """One turn of an "Ask AI" chat: the whole conversation so far (nothing is stored on the server)."""
    endpoint_id: str
    messages: List[ChatMessage] = Field(min_length=1, max_length=100)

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