import os
import json
import hashlib
import secrets
from typing import Optional, List
from models import User, UserInDB, UserCreate

USERS_FILE = "users.json"

def get_encryption_key() -> str:
    """Get encryption key from environment variable."""
    key = os.environ.get("ELMO_SECRET_KEY","my-secret-key")
    if not key:
        raise ValueError("ELMO_SECRET_KEY environment variable not set")
    return key

def hash_password(password: str) -> str:
    """Hash password with encryption key."""
    key = get_encryption_key()
    salted = f"{key}:{password}"
    return hashlib.sha256(salted.encode()).hexdigest()

def verify_password(password: str, password_hash: str) -> bool:
    """Verify password against hash."""
    return hash_password(password) == password_hash

def generate_token() -> str:
    """Generate a random session token."""
    return secrets.token_urlsafe(32)

class LocalAuth:
    def __init__(self):
        self._ensure_default_user()
    
    def _ensure_default_user(self):
        """Create default admin user if no users exist."""
        users = self._load_users()
        if not users:
            default_user = UserInDB(
                username="admin",
                name="Administrator",
                email="admin@localhost",
                groups=["admin"],
                disabled=False,
                password_hash=hash_password("admin")
            )
            self._save_users([default_user])
    
    def _load_users(self) -> List[UserInDB]:
        """Load users from JSON file."""
        if not os.path.exists(USERS_FILE):
            return []
        try:
            with open(USERS_FILE, 'r') as f:
                data = json.load(f)
                return [UserInDB(**item) for item in data]
        except Exception:
            return []
    
    def _save_users(self, users: List[UserInDB]):
        """Save users to JSON file."""
        with open(USERS_FILE, 'w') as f:
            json.dump([u.model_dump() for u in users], f, indent=2)
    
    def authenticate(self, username: str, password: str) -> Optional[User]:
        """Authenticate user and return User if successful."""
        users = self._load_users()
        for user in users:
            if user.username == username and not user.disabled:
                if verify_password(password, user.password_hash):
                    return User(
                        username=user.username,
                        name=user.name,
                        email=user.email,
                        groups=user.groups,
                        disabled=user.disabled
                    )
        return None
    
    def get_user(self, username: str) -> Optional[User]:
        """Get user by username."""
        users = self._load_users()
        for user in users:
            if user.username == username:
                return User(
                    username=user.username,
                    name=user.name,
                    email=user.email,
                    groups=user.groups,
                    disabled=user.disabled
                )
        return None
    
    def create_user(self, user_create: UserCreate) -> Optional[User]:
        """Create a new user."""
        users = self._load_users()
        
        # Check if user already exists
        if any(u.username == user_create.username for u in users):
            return None
        
        new_user = UserInDB(
            username=user_create.username,
            name=user_create.name,
            email=user_create.email,
            groups=user_create.groups,
            disabled=False,
            password_hash=hash_password(user_create.password)
        )
        users.append(new_user)
        self._save_users(users)
        
        return User(
            username=new_user.username,
            name=new_user.name,
            email=new_user.email,
            groups=new_user.groups,
            disabled=new_user.disabled
        )
    
    def list_users(self) -> List[User]:
        """List all users."""
        users = self._load_users()
        return [
            User(
                username=u.username,
                name=u.name,
                email=u.email,
                groups=u.groups,
                disabled=u.disabled
            )
            for u in users
        ]