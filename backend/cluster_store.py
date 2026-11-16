# Storage for Elasticsearch cluster connection configs (SQLite)
# Secrets (password, api_key, client_key) are stored encrypted with a key derived from ELMO_SECRET_KEY.

import logging
from typing import List, Optional

from crypto import encrypt, decrypt, is_encrypted
from database import connect
from models import ClusterConfig

logger = logging.getLogger(__name__)


def _row_to_config(row) -> ClusterConfig:
    return ClusterConfig(
        cluster_uuid=row["cluster_uuid"],
        name=row["name"],
        url=row["url"],
        username=row["username"],
        password=decrypt(row["password"]),
        api_key=decrypt(row["api_key"]),
        verify_certs=bool(row["verify_certs"]),
        ca_cert=row["ca_cert"],
        client_cert=row["client_cert"],
        client_key=decrypt(row["client_key"]),
        k8s_connection=row["k8s_connection"],
        k8s_namespace=row["k8s_namespace"],
        k8s_name=row["k8s_name"],
        k8s_uid=row["k8s_uid"],
    )


class ClusterStore:

    def __init__(self):
        self._encrypt_plaintext()

    def _encrypt_plaintext(self) -> None:
        """Encrypt credentials still stored in plain text (e.g. imported from cluster_configs.json)."""
        with connect() as conn:
            rows = conn.execute("SELECT cluster_uuid, password, api_key FROM clusters").fetchall()
            count = 0
            for r in rows:
                if (r["password"] and not is_encrypted(r["password"])) or (r["api_key"] and not is_encrypted(r["api_key"])):
                    conn.execute(
                        "UPDATE clusters SET password = ?, api_key = ? WHERE cluster_uuid = ?",
                        (encrypt(r["password"]), encrypt(r["api_key"]), r["cluster_uuid"]),
                    )
                    count += 1
        if count:
            logger.info(f"Encrypted stored credentials of {count} clusters")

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
                "INSERT OR REPLACE INTO clusters (cluster_uuid, name, url, username, password, api_key, verify_certs, "
                "ca_cert, client_cert, client_key, k8s_connection, k8s_namespace, k8s_name, k8s_uid) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (config.cluster_uuid, config.name, config.url, config.username, encrypt(config.password),
                 encrypt(config.api_key), int(config.verify_certs), config.ca_cert, config.client_cert,
                 encrypt(config.client_key), config.k8s_connection, config.k8s_namespace, config.k8s_name,
                 config.k8s_uid),
            )

    def delete(self, cluster_uuid: str) -> bool:
        with connect() as conn:
            cur = conn.execute("DELETE FROM clusters WHERE cluster_uuid = ?", (cluster_uuid,))
        return cur.rowcount > 0
