# Elmo

Tool to view stats from Elastic clusters, view tasks kinda like in a task-manager way.  
For now it is read-only: a task viewer (no actions on tasks yet), and maybe we can correlate some tasks to hot threads on the nodes.  
Planned items are marked with *(planned)*, see [ROADMAP.md](ROADMAP.md) for the plan and order.  
Display perf metrics, ingest stats, indexing pressure, system metrics, jvm stats etc. We could have some system metrics overview as well like this: https://github.com/acidvegas/elastop
The backend and frontend will be containerized.
Metrics are collected by our own collector in the backend, which polls Elasticsearch and prepares (parses/transforms/aggregates) the data for the visualizations *(planned)*. [elasticsearch_exporter](https://github.com/prometheus-community/elasticsearch_exporter) stays an option.
The UI could be similar to ECE , where we can check / manage several clusters.
Discovery and management for Elastic clusters on Kubernetes (ECK) as well - to be kinda like a UI for those.

# Description

## DEV container

In order to have a consistent dev environment, we can spin up the dev container.  
Install Python3 in it : `apk add --no-cache python3 py3-pip`


## Backend

Python backend with several components: 
- a class to interact with Elastic clusters
- a class to authenticate against LDAP servers
- an API using FastAPI, which will rely on the ELasticCluster class and gets information from Elasticsearch, servers it through an API for an Angular frontend

### Elastic cluster class

This class takes Elastic cluster connection details and initializes an Elastic client. Provides an interface to query Elastic endpoints. Initially will be able to query health endpoints, node stats, tasks. Will use high and low level API calls.
Targets Elasticsearch 9 first, using the official elasticsearch-py 9 client. Support for 8 comes later, 7 maybe later; version-specific response handling will be kept in a small per-version layer *(planned)*.
The class can connect to Elasticsearch with user/password or API key, optionally with mTLS (client certificate). Https connection is possible without verification, or with custom CAs. Certificates and keys are given as PEM contents (pasted or loaded from a file in the UI), not file paths. Certificate verification checks the chain, expiry and hostname, without the strict RFC 5280 checks of newer Python versions (so older/internal CAs without key usage are accepted, like curl/Kibana do).

### LDAP Authenticator class

This class authenticates users against an LDAP server (simple bind over LDAPS) and obtains the user groups with a group search.
The groups are mapped to the `admin` and `viewer` roles (configurable, see Configuration).  
Login order: local users first (e.g. the local admin as break-glass account), LDAP for usernames that are not local users. LDAP users who are in none of the configured groups cannot log in.

Roles:
- `viewer`: can see all clusters and their data
- `admin`: additionally can add / edit / delete clusters

Local users in the `admin` group are admins, other local users are viewers.

### Backend using FastAPI

This contains the main logic to interact with Elasticsearch clusters, and serve as a backend for the Angular frontend. 
The backend interacts with Elastic clusters using async calls (`AsyncElasticsearch`), so a slow or unreachable cluster does not block other requests. The frontend is served using async calls.
The compiled Angular frontend is served by this backend as well.
The endpoints are protected and can be accessed by authenticated users. The authentication providers are local (sqlite) and ldap. Default user is local and username/pwd is admin/admin, the password has to be changed at the first login.
The responses of this API have a standard format, defined by a model.

Admins can add, edit and delete Elasticsearch clusters. The connection is tested before saving (there is also a separate "Test connection" button). Edit is for connection changes of the same cluster (URL, credentials, certificates, name): the new settings must reach the same cluster (same cluster UUID), a different cluster has to be added as a new one.  
The credentials (password, API key, client key) are stored encrypted using an application encryption key, which is defined with an environment variable. They are never sent back to the UI: on edit, an empty secret field keeps the stored value.  
The clusters are not contacted at startup. The clusters list comes from the stored config (instant), the status of each cluster is loaded separately after login, so an unreachable cluster only delays its own card (at most 5s, no retries).  

Users, clusters and sessions are stored in a SQLite database. Old `users.json` / `cluster_configs.json` files are imported once at the first start.

### Configuration

| Environment variable | Description |
|---|---|
| `ELMO_SECRET_KEY` | Required (unless `ELMO_DEV=1`). Encrypts the stored cluster credentials, e.g. `openssl rand -base64 32`. Keep it stable: if it changes, stored credentials cannot be decrypted anymore. |
| `ELMO_DEV` | `1` for development: allows starting without `ELMO_SECRET_KEY` (insecure dev key). |
| `ELMO_DB_PATH` | SQLite database file, default `elmo.db` (Docker: `/data/elmo.db`, mount a volume on `/data`). |
| `ELMO_CORS_ORIGINS` | Comma separated origins allowed for cross-origin calls. Default none - not needed, the UI is served by the backend or through the dev server proxy. |
| `ELMO_BACKEND_URL` | UI dev server only: backend URL for the `/api` proxy, default `http://localhost:8000`. |

LDAP (enabled when `ELMO_LDAP_URL` is set):

| Environment variable | Description |
|---|---|
| `ELMO_LDAP_URL` | e.g. `ldaps://ldap.example.com:636`. Must be `ldaps://` (plain `ldap://` only with `ELMO_DEV=1`). |
| `ELMO_LDAP_BIND_DN` / `ELMO_LDAP_BIND_PASSWORD` | Service account used to search users and groups. Empty: anonymous search. |
| `ELMO_LDAP_USER_BASE` | Required. Base DN of the user search, e.g. `ou=people,dc=example,dc=com`. |
| `ELMO_LDAP_USER_FILTER` | Default `(uid={username})`. |
| `ELMO_LDAP_GROUP_BASE` | Base DN of the group search, default: `ELMO_LDAP_USER_BASE`. |
| `ELMO_LDAP_GROUP_FILTER` | Default `(\|(member={user_dn})(uniqueMember={user_dn})(memberUid={username}))` - covers `groupOfNames`, `groupOfUniqueNames` and `posixGroup`. |
| `ELMO_LDAP_GROUP_NAME_ATTR` | Group name attribute, default `cn`. |
| `ELMO_LDAP_ADMIN_GROUPS` | Semicolon (`;`) separated group names or DNs giving the `admin` role, e.g. `elmo-admins;cn=ops,ou=groups,dc=example,dc=com`. Matched case-insensitive. |
| `ELMO_LDAP_VIEWER_GROUPS` | Semicolon (`;`) separated group names or DNs giving the `viewer` role. |
| `ELMO_LDAP_CA_CERT` | CA bundle to verify the LDAP server certificate, default: system CAs. |
| `ELMO_LDAP_VERIFY` | `false` disables certificate verification (insecure). |
| `ELMO_LDAP_TIMEOUT` | Seconds, default `10`. |

Roles of LDAP users are resolved at login and kept for the session (24h).

### Models

Contains the model definitions.

## UI

A description of the UI functionalities. 
The backend is providing the data for the UI with the corresponding API calls.

### Login page

The entry / user landing point when unauthenticated.
Passwords are stored hashed with bcrypt (not encrypted, they cannot be decrypted) in the backend Sqlite DB.  
Users who must change their password (e.g. default admin/admin) are sent to the change password page first; the password can also be changed anytime from the toolbar.

### Clusters page

The home page when opening the app and authenticated, contains cards with the added clusters. The cards show up immediately, the status/health/version of each card is loaded separately.

### Cluster health page

Cluster health on top, node tiles below. The page is refreshed automatically (5s / 10s / 30s / 60s / paused, default 10s), polling pauses while the browser tab is hidden. If a refresh fails, the last data stays visible with an "update failed" note. Refresh rate and view are remembered in the browser.

The data comes from one backend endpoint (`GET /api/clusters/{uuid}/nodes/summary`), which prepares a compact summary per node (the UI only renders):
- health data from `GET _cluster/health`
- node data from `GET _nodes/stats/os,jvm,fs` (trimmed with `filter_path`), elected master from `GET _cat/master`
- JVM compressed pointers information from `GET _nodes/jvm`, the value of the `using_compressed_ordinary_object_pointers` field. Static: fetched once, again only when the set of nodes changes.

Timeouts: single attempt (no retries), 10s for node data, 5s for health.

Health bar: status, nodes (data nodes), shards (primary / total), unassigned and relocating/initializing shards (only when > 0), and two cluster-wide flags (green: all nodes OK, yellow: some nodes, red: all nodes, tooltip lists the nodes):
- compressed oops on
- swap off

The detailed health cards are in a collapsible "Health details" section.

The node tiles are shown in a section per tier by default, or all-in-one (one grid sorted by name), switched with an icon.  
Nodes can be filtered by name / IP and by tier (chips with node counts).

Tier of a node: the hottest data tier role (hot > warm > cold > frozen); nodes with only `data` / `data_content` are in the content group; nodes without data role are master, ML or coordinating/ingest.

The node cards have different light colors:
- hot: red
- warm : orange
- cold : blue
- frozen : white
- content: purple
- ML: teal
- master, coordinating, ingest : green

The tiles per node contain:
- name, elected master (star), roles (letters like `_cat/nodes`), IP
- CPU usage and load (1, 5, 15 mins)
- JVM heap usage bar (orange > 75%, red > 85%)
- disk usage bar (orange > 85%, red > 90%, the ES default watermarks) and used / free in GB
- memory used / total
- swap warning (only when swap is enabled)

### Indexing pressure component

This is a great metric to monitor because **Indexing Pressure** is usually the "Canary in the coal mine" for write-heavy clusters. It tells you if your nodes are struggling to keep up with ingestion before they actually crash or start rejecting data.

Here is a breakdown of the derived metrics and how to visualize them, moving from simple status checks to deep analysis.

#### 1. The Saturation Score (Criticality: High)
This is the most direct indicator of health. Elasticsearch has a hard limit (usually 10% of total JVM Heap) dedicated to indexing buffers. If this fills up, you get `429 Too Many Requests`.

*   **Formula:** `current.all_in_bytes` / `limit_in_bytes` * 100
*   **Result:** A percentage (e.g., 65%).
*   **UI Idea:** A circular gauge or progress bar.
    *   **Green:** < 50%
    *   **Yellow:** 50-75% (Warning: Node is busy)
    *   **Red:** > 75% (Danger: Rejections imminent)

#### 2. The Bottleneck Detector (Coordinating vs. Primary vs. Replica)
The JSON breaks pressure down into three stages. Comparing these tells you **where** the problem is:

*   **High Coordinating Pressure** (`current.coordinating_in_bytes`):
    *   *Meaning:* This node is receiving the web request but waiting to distribute data to other nodes.
    *   *Diagnosis:* You are sending too much bulk data specifically to *this* node (Load balancing issue) or the cluster is generally slow.
*   **High Primary Pressure** (`current.primary_in_bytes`):
    *   *Meaning:* The node is struggling to write to its *own* shards.
    *   *Diagnosis:* **Local Disk I/O is slow**, CPU is saturated, or mappings are too complex (nested fields, heavy analyzers).
*   **High Replica Pressure** (`current.replica_in_bytes`):
    *   *Meaning:* The node is waiting for *other* nodes to acknowledge writes.
    *   *Diagnosis:* **Network latency** is high, or the *other* nodes in the cluster are slow.

*   **UI Idea:** A **Stacked Bar Chart** showing the distribution of the 3 types relative to the total used.

#### 3. Rejection Rate (The "Data Loss" Metric)
The `total` section contains rejection counters. Since these are cumulative numbers, you want to calculate the **Rate of Change**.

*   **Formula:** `(Current Rejections - Previous Rejections) / Time Delta`
*   **Metrics:** `coordinating_rejections`, `primary_rejections`, `replica_rejections`.
*   **UI Idea:** A specialized "Error Rate" sparkline. If this is anything other than 0, the node needs a big red warning badge.

#### 4. Integration with JVM Heap (The specific question you asked)
You noticed `limit_in_bytes` (429MB) is roughly 10% of `ml.max_jvm_size` (4GB).

Combining these is powerful for context:

*   **The "Double Donut" or Layered Bar:**
    1.  **Outer Layer (Total JVM):** Shows Total Heap Used vs Free.
    2.  **Inner Layer (Indexing Buffer):** Shows specifically the Indexing Pressure Used vs the Indexing Limit.
*   **Why this matters:**
    *   If **Total Heap** is high (90%) but **Indexing Pressure** is low (5%): Your memory usage comes from **Queries/Search** (Fielddata, Cache) or simply having too many shards.
    *   If **Total Heap** is moderate (50%) but **Indexing Pressure** is high (95%): Your node is healthy, but your ingestion rate is too aggressive for the configuration.

#### Summary of proposed UI logic
When we build the UI module, we should calculate:

1.  **Pressure %**: `(all_in_bytes / limit_in_bytes) * 100`
2.  **Role %**:
    *   `Coordinating %`
    *   `Primary %`
    *   `Replica %`
3.  **Accumulated Rejections**: Since page load (Diff of `total.all_rejections`).

This would look great as a "Writer Performance" card in the Cluster Details > Nodes section.
