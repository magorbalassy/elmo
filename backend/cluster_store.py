# Storage for Elasticsearch cluster connection configs (SQLite)

from typing import List, Optional

from database import connect
from models import ClusterConfig


def _row_to_config(row) -> ClusterConfig:
    return ClusterConfig(
        cluster_uuid=row["cluster_uuid"],
        name=row["name"],
        url=row["url"],
        username=row["username"],
        password=row["password"],
        api_key=row["api_key"],
        verify_certs=bool(row["verify_certs"]),
    )


class ClusterStore:

    def list(self) -> List[ClusterConfig]:
        with connect() as conn:
            rows = conn.execute("SELECT * FROM clusters ORDER BY name").fetchall()
        return [_row_to_config(r) for r in rows]

    def get(self, cluster_uuid: str) -> Optional[ClusterConfig]:
        with connect() as conn:
            row = conn.execute("SELECT * FROM clusters WHERE cluster_uuid = ?", (cluster_uuid,)).fetchone()
        return _row_to_config(row) if row else None

    def save(self, config: ClusterConfig) -> None:
        """Insert or replace a cluster config (cluster_uuid is required)."""
        with connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO clusters (cluster_uuid, name, url, username, password, api_key, verify_certs) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (config.cluster_uuid, config.name, config.url, config.username, config.password,
                 config.api_key, int(config.verify_certs)),
            )

    def delete(self, cluster_uuid: str) -> bool:
        with connect() as conn:
            cur = conn.execute("DELETE FROM clusters WHERE cluster_uuid = ?", (cluster_uuid,))
        return cur.rowcount > 0
