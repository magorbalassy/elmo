# Storage for the LLM endpoints added on the AI page (SQLite). The API key is stored encrypted.

from typing import List, Optional

from crypto import decrypt, encrypt
from database import connect
from models import LlmEndpointConfig


def _row_to_config(row) -> LlmEndpointConfig:
    return LlmEndpointConfig(
        id=row["id"],
        name=row["name"],
        provider=row["provider"],
        base_url=row["base_url"],
        model=row["model"],
        api_key=decrypt(row["api_key"]),
        max_tokens=row["max_tokens"],
        viewers=bool(row["viewers"]),
        verify_certs=bool(row["verify_certs"]),
    )


class LlmStore:

    def list(self) -> List[LlmEndpointConfig]:
        with connect() as conn:
            rows = conn.execute("SELECT * FROM llm_endpoints ORDER BY name").fetchall()
        return [_row_to_config(r) for r in rows]

    def get(self, endpoint_id: str) -> Optional[LlmEndpointConfig]:
        with connect() as conn:
            row = conn.execute("SELECT * FROM llm_endpoints WHERE id = ?", (endpoint_id,)).fetchone()
        return _row_to_config(row) if row else None

    def save(self, e: LlmEndpointConfig) -> None:
        with connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO llm_endpoints (id, name, provider, base_url, model, api_key, max_tokens, viewers, "
                "verify_certs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (e.id, e.name, e.provider, e.base_url, e.model, encrypt(e.api_key), e.max_tokens, int(e.viewers),
                 int(e.verify_certs)),
            )

    def delete(self, endpoint_id: str) -> bool:
        with connect() as conn:
            cur = conn.execute("DELETE FROM llm_endpoints WHERE id = ?", (endpoint_id,))
        return cur.rowcount > 0
