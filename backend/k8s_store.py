# Storage for the Kubernetes connections added in the UI (SQLite). Token and kubeconfig are stored encrypted.

from typing import List, Optional

from crypto import decrypt, encrypt
from database import connect
from models import K8sConnectionConfig

IN_CLUSTER_DISABLED_KEY = "k8s_in_cluster_disabled"


def _row_to_config(row) -> K8sConnectionConfig:
    return K8sConnectionConfig(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        server=row["server"],
        token=decrypt(row["token"]),
        ca_cert=row["ca_cert"],
        verify=bool(row["verify"]),
        kubeconfig=decrypt(row["kubeconfig"]),
        context=row["context"],
    )


class K8sStore:

    def list(self) -> List[K8sConnectionConfig]:
        with connect() as conn:
            rows = conn.execute("SELECT * FROM k8s_connections ORDER BY name").fetchall()
        return [_row_to_config(r) for r in rows]

    def get(self, connection_id: str) -> Optional[K8sConnectionConfig]:
        with connect() as conn:
            row = conn.execute("SELECT * FROM k8s_connections WHERE id = ?", (connection_id,)).fetchone()
        return _row_to_config(row) if row else None

    def save(self, c: K8sConnectionConfig) -> None:
        with connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO k8s_connections (id, name, kind, server, token, ca_cert, verify, kubeconfig, context) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (c.id, c.name, c.kind, c.server, encrypt(c.token), c.ca_cert, int(c.verify), encrypt(c.kubeconfig), c.context),
            )

    def delete(self, connection_id: str) -> bool:
        with connect() as conn:
            cur = conn.execute("DELETE FROM k8s_connections WHERE id = ?", (connection_id,))
        return cur.rowcount > 0

    def in_cluster_disabled(self) -> bool:
        with connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (IN_CLUSTER_DISABLED_KEY,)).fetchone()
        return bool(row and row["value"] == "1")

    def set_in_cluster_disabled(self, disabled: bool) -> None:
        with connect() as conn:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (IN_CLUSTER_DISABLED_KEY, "1" if disabled else "0"))
