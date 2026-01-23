import json
import os
import time
from typing import Optional, Dict, Any
import logging
import secrets

logger = logging.getLogger(__name__)

SESSIONS_FILE = "sessions.json"
SESSION_EXPIRY_SECONDS = 86400  # 24 hours


def generate_token() -> str:
    """Generate a random session token."""
    return secrets.token_urlsafe(32)


class SessionStore:
    """File-based session storage using JSON."""

    def __init__(self, file_path: str = SESSIONS_FILE, expiry_seconds: int = SESSION_EXPIRY_SECONDS):
        self.file_path = file_path
        self.expiry_seconds = expiry_seconds
        self._ensure_file()

    def _ensure_file(self):
        """Create sessions file if it doesn't exist."""
        if not os.path.exists(self.file_path):
            self._save({})

    def _load(self) -> Dict[str, Any]:
        """Load sessions from file."""
        try:
            with open(self.file_path, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Failed to load sessions: {e}")
            return {}

    def _save(self, sessions: Dict[str, Any]):
        """Save sessions to file."""
        try:
            with open(self.file_path, 'w') as f:
                json.dump(sessions, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save sessions: {e}")

    def create(self, user_data: Dict[str, Any]) -> str:
        """Create a new session and return the token."""
        sessions = self._load()
        token = generate_token()
        
        sessions[token] = {
            "user": user_data,
            "created_at": time.time(),
            "last_accessed": time.time()
        }
        
        self._save(sessions)
        logger.info(f"Session created for user: {user_data.get('username')}")
        return token

    def get(self, token: str) -> Optional[Dict[str, Any]]:
        """Get session by token. Returns user data or None if expired/not found."""
        sessions = self._load()
        
        if token not in sessions:
            return None
        
        session = sessions[token]
        
        # Check expiry
        if time.time() - session["created_at"] > self.expiry_seconds:
            self.delete(token)
            return None
        
        # Update last accessed
        session["last_accessed"] = time.time()
        sessions[token] = session
        self._save(sessions)
        
        return session["user"]

    def delete(self, token: str) -> bool:
        """Delete a session. Returns True if deleted, False if not found."""
        sessions = self._load()
        
        if token in sessions:
            user = sessions[token].get("user", {})
            del sessions[token]
            self._save(sessions)
            logger.info(f"Session deleted for user: {user.get('username')}")
            return True
        
        return False

    def cleanup_expired(self):
        """Remove all expired sessions."""
        sessions = self._load()
        now = time.time()
        
        expired = [
            token for token, data in sessions.items()
            if now - data["created_at"] > self.expiry_seconds
        ]
        
        for token in expired:
            del sessions[token]
        
        if expired:
            self._save(sessions)
            logger.info(f"Cleaned up {len(expired)} expired sessions")

    def list_sessions(self) -> Dict[str, Any]:
        """List all active sessions (for debugging)."""
        sessions = self._load()
        return {
            token[:8] + "...": {
                "username": data["user"].get("username"),
                "created_at": data["created_at"],
                "last_accessed": data["last_accessed"]
            }
            for token, data in sessions.items()
        }