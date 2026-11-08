from pydantic import BaseModel
from typing import Optional, List, Any

# --- Cluster Models ---
class ClusterConfig(BaseModel):
    cluster_uuid: Optional[str] = None
    name: Optional[str] = None
    url: str
    username: Optional[str] = None
    password: Optional[str] = None
    api_key: Optional[str] = None
    verify_certs: bool = True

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