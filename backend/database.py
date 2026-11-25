# SQLite storage for users, clusters, sessions and settings.
# A new connection is opened per operation (cheap for SQLite, safe across threads).
# Keep SQL inside the store classes so the storage can be swapped later (e.g. Postgres for multiple replicas).

import json
import logging
import os
import sqlite3
from contextlib import contextmanager
from typing import Iterator

logger = logging.getLogger(__name__)

# Database file location, put it on a volume in Docker/Kubernetes
DB_PATH = os.environ.get("ELMO_DB_PATH", "elmo.db")

# Old JSON files, imported once into the database
LEGACY_USERS_FILE = "users.json"
LEGACY_CLUSTERS_FILE = "cluster_configs.json"

# Schema migrations, applied in order. Never change an existing entry, only append new ones.
MIGRATIONS = [
    # 1: initial schema
    """
    CREATE TABLE users (
        username      TEXT PRIMARY KEY,
        name          TEXT,
        email         TEXT,
        groups        TEXT NOT NULL DEFAULT '[]',
        disabled      INTEGER NOT NULL DEFAULT 0,
        password_hash TEXT NOT NULL
    );
    CREATE TABLE clusters (
        cluster_uuid  TEXT PRIMARY KEY,
        name          TEXT,
        url           TEXT NOT NULL,
        username      TEXT,
        password      TEXT,
        api_key       TEXT,
        verify_certs  INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE sessions (
        token_hash    TEXT PRIMARY KEY,
        user          TEXT NOT NULL,
        created_at    REAL NOT NULL,
        last_accessed REAL NOT NULL
    );
    CREATE INDEX idx_sessions_created_at ON sessions(created_at);
    CREATE TABLE meta (
        key   TEXT PRIMARY KEY,
        value TEXT
    );
    """,
    # 2: forced password change (e.g. default admin/admin)
    """
    ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0;
    """,
    # 3: TLS options of clusters (PEM contents; client_key is stored encrypted)
    """
    ALTER TABLE clusters ADD COLUMN ca_cert TEXT;
    ALTER TABLE clusters ADD COLUMN client_cert TEXT;
    ALTER TABLE clusters ADD COLUMN client_key TEXT;
    """,
    # 4: collector polling interval per cluster and data type (missing rows = defaults)
    """
    CREATE TABLE poll_intervals (
        cluster_uuid TEXT NOT NULL,
        data_type    TEXT NOT NULL,
        seconds      INTEGER NOT NULL,
        PRIMARY KEY (cluster_uuid, data_type)
    );
    """,
    # 5: background polling on / off per cluster ("*") and data type (missing rows = on);
    # an interval of 0 ("manual refresh only") becomes off
    """
    CREATE TABLE poll_enabled (
        cluster_uuid TEXT NOT NULL,
        data_type    TEXT NOT NULL,
        enabled      INTEGER NOT NULL,
        PRIMARY KEY (cluster_uuid, data_type)
    );
    INSERT INTO poll_enabled (cluster_uuid, data_type, enabled)
        SELECT cluster_uuid, data_type, 0 FROM poll_intervals WHERE seconds = 0;
    """,
    # 6: Elasticsearch resource of clusters added from the Kubernetes (ECK) discovery
    """
    ALTER TABLE clusters ADD COLUMN k8s_namespace TEXT;
    ALTER TABLE clusters ADD COLUMN k8s_name TEXT;
    """,
    # 7: Kubernetes connections added in the UI (token / kubeconfig secrets encrypted); clusters remember which
    # connection they were discovered with (the ones added before came from the ELMO_KUBECONFIG connection, "env")
    """
    CREATE TABLE k8s_connections (
        id         TEXT PRIMARY KEY,
        name       TEXT NOT NULL,
        kind       TEXT NOT NULL,
        server     TEXT,
        token      TEXT,
        ca_cert    TEXT,
        verify     INTEGER NOT NULL DEFAULT 1,
        kubeconfig TEXT,
        context    TEXT
    );
    ALTER TABLE clusters ADD COLUMN k8s_connection TEXT;
    UPDATE clusters SET k8s_connection = 'env' WHERE k8s_name IS NOT NULL;
    """,
    # 8: uid of the Elasticsearch resource, so a cluster reachable through several connections is recognised as one
    """
    ALTER TABLE clusters ADD COLUMN k8s_uid TEXT;
    """,
    # 9: LLM endpoints for "Ask AI" (API key encrypted)
    """
    CREATE TABLE llm_endpoints (
        id           TEXT PRIMARY KEY,
        name         TEXT NOT NULL,
        provider     TEXT NOT NULL,
        base_url     TEXT NOT NULL,
        model        TEXT NOT NULL,
        api_key      TEXT,
        max_tokens   INTEGER,
        viewers      INTEGER NOT NULL DEFAULT 1,
        verify_certs INTEGER NOT NULL DEFAULT 1
    );
    """,
    # 10: performance history on disk per cluster ("*": defaults, copied to a cluster when first used)
    """
    CREATE TABLE history_settings (
        cluster_uuid TEXT PRIMARY KEY,
        compress     INTEGER NOT NULL,
        full_hours   INTEGER NOT NULL,
        minute_hours INTEGER NOT NULL,
        five_hours   INTEGER NOT NULL
    );
    INSERT INTO history_settings (cluster_uuid, compress, full_hours, minute_hours, five_hours) VALUES ('*', 1, 24, 24, 120);
    """,
    # 11: LDAP settings from Settings > LDAP, one row per field (JSON values; bind_password encrypted)
    """
    CREATE TABLE ldap_settings (
        key   TEXT PRIMARY KEY,
        value TEXT
    );
    """,
]


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Open a connection, commit on success, rollback on error."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create/upgrade the schema and import the old JSON files once."""
    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    with connect() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            logger.info(f"Applying database migration {i}")
            conn.executescript(sql)
            conn.execute(f"PRAGMA user_version = {i}")

    _import_legacy_json()


def _import_legacy_json() -> None:
    """One-time import of users.json and cluster_configs.json (the files are left in place)."""
    with connect() as conn:
        if conn.execute("SELECT 1 FROM meta WHERE key = 'legacy_json_imported'").fetchone():
            return

        if os.path.exists(LEGACY_USERS_FILE):
            try:
                with open(LEGACY_USERS_FILE) as f:
                    users = json.load(f)
                for u in users:
                    conn.execute(
                        "INSERT OR IGNORE INTO users (username, name, email, groups, disabled, password_hash) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (u["username"], u.get("name"), u.get("email"), json.dumps(u.get("groups", [])),
                         int(u.get("disabled", False)), u["password_hash"]),
                    )
                logger.info(f"Imported {len(users)} users from {LEGACY_USERS_FILE}")
            except Exception as e:
                logger.error(f"Failed to import {LEGACY_USERS_FILE}: {e}")

        if os.path.exists(LEGACY_CLUSTERS_FILE):
            try:
                with open(LEGACY_CLUSTERS_FILE) as f:
                    clusters = json.load(f)
                imported = 0
                for c in clusters:
                    if not c.get("cluster_uuid"):
                        logger.warning(f"Skipping cluster {c.get('name')} without UUID")
                        continue
                    conn.execute(
                        "INSERT OR IGNORE INTO clusters (cluster_uuid, name, url, username, password, api_key, verify_certs) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (c["cluster_uuid"], c.get("name"), c["url"], c.get("username"), c.get("password"),
                         c.get("api_key"), int(c.get("verify_certs", True))),
                    )
                    imported += 1
                logger.info(f"Imported {imported} clusters from {LEGACY_CLUSTERS_FILE}")
            except Exception as e:
                logger.error(f"Failed to import {LEGACY_CLUSTERS_FILE}: {e}")

        conn.execute("INSERT INTO meta (key, value) VALUES ('legacy_json_imported', '1')")
