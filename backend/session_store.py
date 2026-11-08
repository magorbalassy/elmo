import hashlib
import json
import time
from typing import Optional, Dict, Any
import logging
import secrets

from database import connect

logger = logging.getLogger(__name__)

SESSION_EXPIRY_SECONDS = 86400  # 24 hours


def generate_token() -> str:
    """Generate a random session token."""
    return secrets.token_urlsafe(32)


def _hash_token(token: str) -> str:
    """Only the token hash is stored, so a leaked database does not expose usable sessions."""
    return hashlib.sha256(token.encode()).hexdigest()


class SessionStore:
    """Session storage in SQLite."""

    def __init__(self, expiry_seconds: int = SESSION_EXPIRY_SECONDS):
        self.expiry_seconds = expiry_seconds

    def create(self, user_data: Dict[str, Any]) -> str:
        """Create a new session and return the token."""
        token = generate_token()
        now = time.time()
        with connect() as conn:
            conn.execute(
                "INSERT INTO sessions (token_hash, user, created_at, last_accessed) VALUES (?, ?, ?, ?)",
                (_hash_token(token), json.dumps(user_data), now, now),
            )
        logger.info(f"Session created for user: {user_data.get('username')}")
        return token

    def get(self, token: str) -> Optional[Dict[str, Any]]:
        """Get session by token. Returns user data or None if expired/not found."""
        token_hash = _hash_token(token)
        now = time.time()
        with connect() as conn:
            row = conn.execute(
                "SELECT user, created_at FROM sessions WHERE token_hash = ?", (token_hash,)
            ).fetchone()
            if not row:
                return None

            # Check expiry
            if now - row["created_at"] > self.expiry_seconds:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                return None

            conn.execute("UPDATE sessions SET last_accessed = ? WHERE token_hash = ?", (now, token_hash))
        return json.loads(row["user"])

    def delete(self, token: str) -> bool:
        """Delete a session. Returns True if deleted, False if not found."""
        with connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))
        if cur.rowcount:
            logger.info("Session deleted")
        return cur.rowcount > 0

    def cleanup_expired(self):
        """Remove all expired sessions."""
        with connect() as conn:
            cur = conn.execute(
                "DELETE FROM sessions WHERE created_at < ?", (time.time() - self.expiry_seconds,)
            )
        if cur.rowcount:
            logger.info(f"Cleaned up {cur.rowcount} expired sessions")

    def list_sessions(self) -> Dict[str, Any]:
        """List all active sessions (for debugging)."""
        with connect() as conn:
            rows = conn.execute("SELECT token_hash, user, created_at, last_accessed FROM sessions").fetchall()
        return {
            r["token_hash"][:8] + "...": {
                "username": json.loads(r["user"]).get("username"),
                "created_at": r["created_at"],
                "last_accessed": r["last_accessed"]
            }
            for r in rows
        }
