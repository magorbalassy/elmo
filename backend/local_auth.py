import os
import json
import hashlib
from typing import Optional, List
from database import connect
from models import User, UserInDB, UserCreate


def get_encryption_key() -> str:
    """Get encryption key from environment variable."""
    return os.environ.get("ELMO_SECRET_KEY", "my-secret-key")


def hash_password(password: str) -> str:
    """Hash password with encryption key."""
    key = get_encryption_key()
    salted = f"{key}:{password}"
    return hashlib.sha256(salted.encode()).hexdigest()


def verify_password(password: str, password_hash: str) -> bool:
    """Verify password against hash."""
    return hash_password(password) == password_hash


def _row_to_user(row) -> UserInDB:
    return UserInDB(
        username=row["username"],
        name=row["name"],
        email=row["email"],
        groups=json.loads(row["groups"]),
        disabled=bool(row["disabled"]),
        password_hash=row["password_hash"],
    )


def _public(user: UserInDB) -> User:
    """Strip the password hash."""
    return User(**user.model_dump(exclude={"password_hash"}))


class LocalAuth:
    def __init__(self):
        self._ensure_default_user()

    def _ensure_default_user(self):
        """Create default admin user if no users exist."""
        with connect() as conn:
            if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                return
        self._insert(UserInDB(
            username="admin",
            name="Administrator",
            email="admin@localhost",
            groups=["admin"],
            disabled=False,
            password_hash=hash_password("admin")
        ))

    def _insert(self, user: UserInDB):
        with connect() as conn:
            conn.execute(
                "INSERT INTO users (username, name, email, groups, disabled, password_hash) VALUES (?, ?, ?, ?, ?, ?)",
                (user.username, user.name, user.email, json.dumps(user.groups), int(user.disabled), user.password_hash),
            )

    def _get_in_db(self, username: str) -> Optional[UserInDB]:
        with connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return _row_to_user(row) if row else None

    def authenticate(self, username: str, password: str) -> Optional[User]:
        """Authenticate user and return User if successful."""
        user = self._get_in_db(username)
        if user and not user.disabled and verify_password(password, user.password_hash):
            return _public(user)
        return None

    def get_user(self, username: str) -> Optional[User]:
        """Get user by username."""
        user = self._get_in_db(username)
        return _public(user) if user else None

    def create_user(self, user_create: UserCreate) -> Optional[User]:
        """Create a new user. Returns None if the username already exists."""
        if self._get_in_db(user_create.username):
            return None

        new_user = UserInDB(
            username=user_create.username,
            name=user_create.name,
            email=user_create.email,
            groups=user_create.groups,
            disabled=False,
            password_hash=hash_password(user_create.password)
        )
        self._insert(new_user)
        return _public(new_user)

    def list_users(self) -> List[User]:
        """List all users."""
        with connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY username").fetchall()
        return [_public(_row_to_user(r)) for r in rows]
