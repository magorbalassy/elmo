import json
import logging
from typing import Optional, List, Tuple
from config import PASSWORD_MIN_LENGTH, PASSWORD_MAX_BYTES
from crypto import hash_password, verify_password, is_legacy_hash
from database import connect
from models import User, UserInDB, UserCreate

logger = logging.getLogger(__name__)

DEFAULT_ADMIN = ("admin", "admin")


def validate_new_password(password: str) -> Optional[str]:
    """Return an error message if the password does not meet the rules, else None."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters"
    if len(password.encode()) > PASSWORD_MAX_BYTES:
        return f"Password must be at most {PASSWORD_MAX_BYTES} bytes"
    return None


def _row_to_user(row) -> UserInDB:
    return UserInDB(
        username=row["username"],
        name=row["name"],
        email=row["email"],
        groups=json.loads(row["groups"]),
        disabled=bool(row["disabled"]),
        must_change_password=bool(row["must_change_password"]),
        password_hash=row["password_hash"],
    )


def _public(user: UserInDB) -> User:
    """Strip the password hash. Local users in the "admin" group get the admin role, others viewer."""
    roles = ["admin"] if "admin" in user.groups else ["viewer"]
    return User(**user.model_dump(exclude={"password_hash", "roles", "source"}), roles=roles, source="local")


class LocalAuth:
    def __init__(self):
        self._ensure_default_user()

    def _ensure_default_user(self):
        """Create default admin user if no users exist. The password must be changed at first login."""
        with connect() as conn:
            if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                return
        self._insert(UserInDB(
            username=DEFAULT_ADMIN[0],
            name="Administrator",
            email="admin@localhost",
            groups=["admin"],
            disabled=False,
            must_change_password=True,
            password_hash=hash_password(DEFAULT_ADMIN[1])
        ))

    def _insert(self, user: UserInDB):
        with connect() as conn:
            conn.execute(
                "INSERT INTO users (username, name, email, groups, disabled, must_change_password, password_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user.username, user.name, user.email, json.dumps(user.groups), int(user.disabled),
                 int(user.must_change_password), user.password_hash),
            )

    def _update_password(self, username: str, password_hash: str, must_change: bool):
        with connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = ? WHERE username = ?",
                (password_hash, int(must_change), username),
            )

    def _get_in_db(self, username: str) -> Optional[UserInDB]:
        with connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return _row_to_user(row) if row else None

    def authenticate(self, username: str, password: str) -> Optional[User]:
        """Authenticate user and return User if successful."""
        user = self._get_in_db(username)
        if not user or user.disabled or not verify_password(password, user.password_hash):
            return None

        # Default credentials always have to be changed
        if (username, password) == DEFAULT_ADMIN:
            user.must_change_password = True

        # Upgrade old sha256 hashes to bcrypt on successful login
        if is_legacy_hash(user.password_hash):
            logger.info(f"Upgrading password hash of user {username} to bcrypt")
            user.password_hash = hash_password(password)
            self._update_password(username, user.password_hash, user.must_change_password)
        elif user.must_change_password:
            self._update_password(username, user.password_hash, True)

        return _public(user)

    def change_password(self, username: str, current_password: str, new_password: str) -> Tuple[bool, Optional[str]]:
        """Change a user's password. Returns (success, error message)."""
        user = self._get_in_db(username)
        if not user or user.disabled or not verify_password(current_password, user.password_hash):
            return False, "Current password is incorrect"
        error = validate_new_password(new_password)
        if error:
            return False, error
        if new_password == current_password:
            return False, "New password must be different from the current one"
        if (username, new_password) == DEFAULT_ADMIN:
            return False, "Default password is not allowed"
        self._update_password(username, hash_password(new_password), False)
        logger.info(f"Password changed for user {username}")
        return True, None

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
