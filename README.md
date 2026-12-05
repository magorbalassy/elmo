# Elmo - Elastic Monitor

<img src="elmo-ui-mat/public/elmo-logo.svg" alt="Elmo logo" width="96">

Elmo is a web UI for teams that look after many Elasticsearch clusters, including large ones (100+ nodes).
Add your clusters once, then everyone on the team can see them in one place, similar to the ECE admin UI.

What you can see today (read-only):

- **Health:** cluster status and a health advisor that explains what is wrong and what to check.
- **Nodes:** node tiles per tier, all in one grid, or a nodes table.
- **Performance:** indexing, search, thread pools, JVM and GC, merges, caches, circuit breakers, disk and network per node, with charts stored on disk (7 days by default), live or from a start time.
- **Indexing pressure:** memory use against the limit per node and per tier, the bottleneck stage (coordinating, primary or replica) and rejections.
- **Ingest:** pipelines with docs/s, time per doc and failures, plus their processors.
- **ILM:** indices in the ERROR step or stuck in one step, with the reason, and the policies with their phases.
- **Indices, shards and tasks:** indices and data streams with ILM, unassigned shards with the allocation explanation, recoveries, and running tasks.
- **Snapshots:** SLM policies with their last success / failure, repositories, running and recent snapshots.
- **Jobs:** transforms, ML anomaly detection jobs with their datafeeds and CCR follower indices, failed ones first.
- **Certificates & license:** expiry of the TLS certificates and the license, with advisor warnings.
- **Ask AI:** send the open page (cluster health, performance, a node), hot threads, advisor findings or shard explanations to an LLM (OpenAI-compatible or Anthropic) and chat about them.
- **Pending tasks:** cluster state changes waiting for the master, per priority and kind, the longest waiting.
- **Hot threads:** the busiest threads of the node with the highest CPU, or of any nodes you pick, captured on demand.

How it works:

- A FastAPI backend polls each cluster in the background, each data type at its own interval. All users share the same samples, so opening a page does not add load on the cluster.
- The Angular Material UI reads from the backend. It has a light and a dark theme.
- Login uses LDAP groups mapped to `viewer` and `admin` roles, with a local admin account as fallback. LDAP is set up in Settings > LDAP (with test buttons) or with environment variables. Cluster credentials are stored encrypted.
- Runs as a Docker image (standalone or on Kubernetes with the Helm chart) or from the release zip.
- Supports Elasticsearch 9 and 8 (tested on 8.19), several versions side by side.
- Discovers the clusters run by Elastic Cloud on Kubernetes (ECK) through Kubernetes connections added in the UI; an admin adds them with one click.

Next on the list: actions for admins (cancelling tasks, for example).
Planned items below are marked with *(planned)*; [ROADMAP.md](ROADMAP.md) has the plan and the order.

License: [Apache-2.0](LICENSE).

## Read-only API key for a cluster

Elmo only reads, so give it a read-only API key. Create it in Kibana Dev Tools (as a user who may create API keys):

```
POST /_security/api_key
{
  "name": "elmo-monitor",
  "role_descriptors": {
    "elmo_monitor": {
      "cluster": ["monitor", "read_ilm", "read_slm", "monitor_snapshot"],
      "indices": [
        { "names": ["*"], "privileges": ["monitor", "view_index_metadata"], "allow_restricted_indices": true }
      ]
    }
  }
}
```

In Elmo, add the cluster with authentication "API key" and paste the `encoded` value of the response.
With user/password instead, give that user a role with the same privileges.

# Description

## DEV container

In order to have a consistent dev environment, we can spin up the dev container.  
Install Python3 in it : `apk add --no-cache python3 py3-pip`


## Backend

Python backend with several components: 
- a class to interact with Elastic clusters
- a class to authenticate against LDAP servers
- an API using FastAPI, which will rely on the ELasticCluster class and gets information from Elasticsearch, servers it through an API for an Angular frontend

### Tests and CI

```bash
cd backend
pip install -r requirements-dev.txt
ruff check .                                  # lint (pyflakes + basic errors, see ruff.toml)
pytest                                        # unit tests; API tests are skipped without ES_URL
ES_URL=http://127.0.0.1:9200 pytest           # + API tests against an Elasticsearch 9 with security disabled
```

Unit tests (`tests/test_node_summary.py`, `tests/test_collector.py`) need nothing. The API tests (`tests/test_api.py`) run the whole app in a temp directory
(legacy JSON import, login / password change, clusters, collector, polling, restart) against the Elasticsearch at `ES_URL`.

GitHub Actions (`.github/workflows/ci.yml`) runs on every push to `main` and on pull requests: backend lint and the UI build. The tests are run locally (with an Elasticsearch) before committing / merging.

### Release package

Pushing a version tag builds a zip with the backend + built UI + `start.sh` and attaches it to a GitHub Release (`.github/workflows/release.yml`):

```bash
git tag v0.2 && git push origin v0.2
```

On the test machine: unzip, set `ELMO_SECRET_KEY`, run `./start.sh` (Python 3.11+, no Node needed; see `dev/package/README.md`, included in the zip).
The same zip can be built locally with `dev/package.sh <version>` after `npm run build` (output in `dist/`).

### Docker image

The "Build and Push Docker Image" workflow (`.github/workflows/docker-publish.yml`) runs on a version tag and pushes the image to Docker Hub as `0.2.24`, `0.2` and `latest`;
started by hand on main it pushes `edge`. It also updates the Docker Hub page from [DOCKERHUB.md](DOCKERHUB.md) (how to run it, volumes, environment variables). The `DOCKER_TOKEN` secret needs the Read, Write, Delete scope for the page update.

### Helm chart

The chart is in `deploy/helm/elmo`. The "Publish Helm Chart" workflow (`.github/workflows/helm-publish.yml`) runs on a version tag and pushes it to GHCR with the same version (`v0.2.16` → chart `0.2.16`, image tag `0.2.16`).

```bash
helm install elmo oci://ghcr.io/magorbalassy/charts/elmo --version 0.2.24 -n elmo --create-namespace
kubectl -n elmo port-forward svc/elmo 8000:8000
```

Values (see `values.yaml`):
- `secretKey.value` / `secretKey.existingSecret`: the `ELMO_SECRET_KEY`. Neither set: a random key is created once in the `<fullname>-secret-key` Secret (`elmo-secret-key` for the release `elmo`); it is kept on upgrades and on uninstall. Back it up.
- `persistence`: the volume on `/data` with both databases, 5 GiB by default (`storageClass`, `existingClaim`).
- `discovery.enabled`: read-only ECK discovery in this Kubernetes cluster (the same access as `deploy/k8s-discovery-rbac.yaml`, for the chart's service account), off by default; `discovery.readSecrets` also reads the ECK CA and `elastic` user Secrets.
- `ldap.*`: the `ELMO_LDAP_*` variables; the bind password from `ldap.bindPassword` or `ldap.existingSecret`, the CA from `ldap.caCert.secretName` / `configMapName`. Optional: leave `ldap.url` empty to set LDAP up in Settings > LDAP instead (values set here are read-only there).
- `ingress.*`: optional Ingress, off by default.
- Always one replica (SQLite and the pollers); the old pod stops before the new one starts. Runs as uid 10001 (non-root).

### Elastic cluster class

This class takes Elastic cluster connection details and initializes an Elastic client. Provides an interface to query Elastic endpoints. Initially will be able to query health endpoints, node stats, tasks. Will use high and low level API calls.
Supports Elasticsearch 9 and 8, one client class per major version (7 maybe later). On connect, a plain `GET /` (accepted by every version) reads the version, then the matching class is used:
- 9 (and unknown versions): `ElasticCluster` (`elastic_cluster.py`), with the official elasticsearch-py 9 client.
- 8: `ElasticCluster8` (`es_http.py`). The official 8 and 9 clients can't be installed side by side (both are the `elasticsearch` package), so it uses `elastic_transport`, the HTTP layer of the official clients, with plain JSON requests.
  The calls are in the version-independent base class `HttpCluster`; `ElasticCluster8` only overrides what differs on 8. A 7.x class, or 9 moved to the same base later, would be one more subclass.

Both classes have the same methods and raise the same exceptions (same error messages in the UI). Clusters that are not reachable at startup get their class when they are reached (retried every 60s, and when the clusters page asks for their status).
The class can connect to Elasticsearch with user/password or API key, optionally with mTLS (client certificate). Https connection is possible without verification, or with custom CAs. Certificates and keys are given as PEM contents (pasted or loaded from a file in the UI), not file paths. Certificate verification checks the chain, expiry and hostname, without the strict RFC 5280 checks of newer Python versions (so older/internal CAs without key usage are accepted, like curl/Kibana do).

### LDAP Authenticator class

This class authenticates users against an LDAP server (simple bind over LDAPS) and obtains the user groups with a group search.
The groups are mapped to the `admin` and `viewer` roles (configurable in Settings > LDAP or with environment variables, see Configuration).  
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
The clusters list comes from the stored config (instant), the status of each cluster is loaded separately after login, so an unreachable cluster only delays its own card (at most 5s, no retries). Background polling (see "Collector") starts for every cluster at startup.  

#### Collector

The pages do not query Elasticsearch directly: the collector (`backend/collector.py`) polls the clusters in the background and keeps the last sample per cluster and data type; the pages only read these samples.
- Background polling per cluster and data type, whether anyone looks or not. It can be turned off for a whole cluster (the "Polling" toggle on the cluster page) or per data type (the polling panel next to it, the tune icon); admins change it, viewers see it. A data type that is off is fetched only with the refresh button; its pages show the cached data with a "Polling off" note.
- Several viewers of the same cluster share one sample, so the load on Elasticsearch does not grow with the number of users. Requests arriving together share one fetch.
- Polling interval per cluster and data type (stored in the database, missing = default): node stats 10s, indexing pressure 10s, performance 10s, health 30s, tasks 30s, pending tasks 30s, ingest pipelines 30s, jobs 60s, cluster settings 5m, health advisor 5m, snapshots 30m; shards, indices and index rates on auto: by shard count (cluster health), 30s under 2,000 shards, 60s up to 10,000, 120s above ("Auto" in the polling panel; a value set by hand wins). Intervals 5s to 1h. Each data type is fetched again when its interval has passed since the previous fetch started.
- The pages read the backend just after the next sample is expected (`next_in` returned with the data), every 30s while the data type is off, and not at all while the browser tab is hidden.
- The polling panel shows per data type when it was fetched last, how long it took and the last error.
- The refresh button asks for a new sample (unless the current one is younger than 5s).
- Errors are cached too, and after a failed fetch the wait of that data type doubles per consecutive failure (from its interval, at most 5 minutes; reset by the first success), so an unreachable cluster is asked less and less often. The refresh button always tries at once; the polling panel shows the failures and "retry in". Each fetch is a single attempt (no retries), at most 10s.
- Rates (index/s, search/s, rejections/s, old GC) are computed from the previous node stats sample, using the timestamps reported by Elasticsearch. The first sample, a new node or a restarted node (counter went down) show "-" until the next sample.
- One backend replica only: with several replicas each one would poll Elasticsearch on its own.

Endpoints (all `?refresh=true` for a new sample): `/nodes/summary` (node stats + health), `/nodes/pressure` (with `metrics` and `since` / `start` / `end` / `resolution` for the history, see "History"), `/performance` (the same, `node` for one node), `/health`, `/shards` (counts per state / node / unassigned reason, shards not started, active recoveries; with `node` the shards of one node), `/shards/list` (largest shards matching `search` / `state` / `node`, `limit`), `/shards/explain` (allocation explain of one copy, on demand), `/indices` (counts, first `limit` indices by `sort` matching `search` / `health` / `hide_system` / `write_only`, `view=flat|streams`, `rates` for indexing / search rates), `/indices/{index}/detail` (on demand), `/nodes/{id}/hot_threads` (on demand), `/hot_threads` (several nodes, split per node, on demand), `/snapshots` (SLM, repositories, running and newest snapshots), `/tasks` (counts per action / node, the 100 longest running), `/pending_tasks` (counts per priority / kind, the 500 longest waiting), `/ingest` (pipelines, with `metrics` and the history parameters), `/history` (how far back each resolution goes), `/ingest/pipelines/{name}` (processors on demand, busiest nodes), `/settings` (API settings with their fallback, explicitly set node settings), and `GET/PUT /polling` (on / off per cluster and data type, intervals with null = auto, last fetch per data type; PUT admin only).

Users, clusters and sessions are stored in a SQLite database. Old `users.json` / `cluster_configs.json` files are imported once at the first start.

### Configuration

| Environment variable | Description |
|---|---|
| `ELMO_SECRET_KEY` | Required (unless `ELMO_DEV=1`). Encrypts the stored cluster credentials, e.g. `openssl rand -base64 32`. Keep it stable: if it changes, stored credentials cannot be decrypted anymore. |
| `ELMO_DEV` | `1` for development: allows starting without `ELMO_SECRET_KEY` (insecure dev key). |
| `ELMO_DB_PATH` | SQLite database file, default `elmo.db` (Docker: `/data/elmo.db`, mount a volume on `/data`). |
| `ELMO_HISTORY_DB_PATH` | SQLite file of the chart history, default `elmo-history.db` next to `ELMO_DB_PATH` (Docker: `/data/elmo-history.db`). |
| `ELMO_BACKEND_URL` | UI dev server only: backend URL for the `/api` proxy, default `http://localhost:8000`. |
| `ELMO_HOST` / `ELMO_PORT` | Listen address, default `0.0.0.0` / `8000` (release package and Docker image). |
| `ELMO_SSL_CERTFILE` / `ELMO_SSL_KEYFILE` | Certificate (with the chain) and private key in PEM: Elmo serves HTTPS. Both or neither, else it doesn't start. |
| `ELMO_SSL_KEYFILE_PASSWORD` | Password of the private key, if it has one. |

#### HTTPS

The release package (`start.sh`) and the Docker image start Elmo with `backend/serve.py`, which serves HTTPS when
`ELMO_SSL_CERTFILE` and `ELMO_SSL_KEYFILE` are set (on the same port, set `ELMO_PORT` to change it):

```bash
docker run -d --name elmo -p 8443:8443 --env-file elmo.env -e ELMO_PORT=8443 \
  -e ELMO_SSL_CERTFILE=/tls/fullchain.pem -e ELMO_SSL_KEYFILE=/tls/privkey.pem \
  -v /etc/elmo/tls:/tls:ro -v elmo-data:/data magorbalassy/elmo:latest
```

The files must be readable by the container user (uid 10001 with the Helm chart). In Kubernetes, use the Ingress (`ingress.tls`)
instead. Or put a reverse proxy with the certificate in front, e.g. nginx:

```nginx
server {
    listen 443 ssl;
    server_name elmo.example.com;
    ssl_certificate     /etc/ssl/elmo/fullchain.pem;
    ssl_certificate_key /etc/ssl/elmo/privkey.pem;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 300s;   # long Ask AI answers
    }
}
```

and start Elmo with `ELMO_HOST=127.0.0.1`, so port 8000 is not reachable from outside.

LDAP is set up in Settings > LDAP, or with these variables (on when `ELMO_LDAP_URL` is set). A variable that is set wins
over the page for its field, which the page then shows read-only; empty variables count as not set. When `ELMO_LDAP_URL` is
set, Elmo does not start with unusable LDAP settings (e.g. no user base).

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
| `ELMO_LDAP_CA_CERT` | CA bundle file to verify the LDAP server certificate, default: system CAs. (The page takes the CA as pasted PEM instead.) |
| `ELMO_LDAP_VERIFY` | `false` disables certificate verification (insecure). |
| `ELMO_LDAP_TIMEOUT` | Seconds, default `10`. |

Roles of LDAP users are resolved at login and kept for the session (24h).

Kubernetes (ECK) discovery: Kubernetes connections are added by admins in Settings > Kubernetes (no configuration needed).
Optionally, a kubeconfig file can be given as an extra, non-editable connection:

| Variable | Description |
|---|---|
| `ELMO_K8S_DISCOVERY` | `1` adds the kubeconfig file below as a connection. Default off. |
| `ELMO_KUBECONFIG` | Kubeconfig file for that connection, default `~/.kube/config` (current context). |

When Elmo runs in a pod, its own Kubernetes cluster is offered automatically (the pod's service account) if the service
account may list the resources; admins can turn it off.

Needed Kubernetes permissions (cluster-wide): `get`/`list` on `elasticsearches.elasticsearch.k8s.elastic.co`, and `get` on
`secrets` - the `<name>-es-http-certs-public` secret (public CA) and, for the read-only API key, `<name>-es-elastic-user`.
[deploy/k8s-discovery-rbac.yaml](deploy/k8s-discovery-rbac.yaml) creates such a read-only ServiceAccount; its token is created with
`kubectl -n elmo create token elmo-discovery --duration=8760h`. Uploaded kubeconfigs may only use token or embedded client
certificate users: exec / auth-provider plugins (aws, gcloud, oidc) are rejected, as they would run programs on the Elmo server.
Tokens and kubeconfigs are stored encrypted.
With the read-only API key option, Elmo connects once with the `elastic` user and creates the API key `elmo-monitor`
(cluster: `monitor`, `read_ilm`, `read_slm`, `monitor_snapshot`; all indices: `monitor`, `view_index_metadata`, no expiry); only the key is stored, encrypted.
Deleting the cluster in Elmo cancels that key again (keys entered by an admin are left alone); if it fails, a warning is shown.
The default URL is the ECK service, `https://<name>-es-http.<namespace>.svc:9200`, reachable from inside the Kubernetes cluster.

### Models

Contains the model definitions.

## UI

A description of the UI functionalities. 
The backend is providing the data for the UI with the corresponding API calls.

Header: menu button, logo and name (opens the clusters page), cluster picker, dark mode, user. The menu button collapses the sidebar to icons only (names as tooltips); remembered in the browser.
The logo (`elmo-ui-mat/public/elmo-logo.svg`) is also the browser tab icon.

### Login page

The entry / user landing point when unauthenticated.
Passwords are stored hashed with bcrypt (not encrypted, they cannot be decrypted) in the backend Sqlite DB.  
Users who must change their password (e.g. default admin/admin) are sent to the change password page first; the password can also be changed anytime from the toolbar.

### Clusters page

The home page when opening the app and authenticated, contains cards with the added clusters. The cards show up immediately, the status/health/version of each card is loaded separately.

Each card also shows nodes, shards (unassigned in red), heap and disk of the fullest node, indexing and search per second and the advisor's critical / warning counts (they open the Health page). Nodes and shards come from the cluster health; the rest is read from the samples Elmo has collected (never fetched for the card, "-" until there is one). Refreshed every 30 seconds. The Elasticsearch cluster name is shown only when it differs from the card title.

### Settings page

Admins only (sidebar "Settings"), one tab each, in the URL (`/settings/ai`, `/settings/kubernetes`, `/settings/history`,
`/settings/ldap`; the old `/ai` and `/kubernetes` links lead there).

### LDAP (Settings > LDAP)

Admins only. All the LDAP settings in one form: an "Enable LDAP login" switch, server (URL, bind DN and password, CA
certificate as pasted PEM, verify, timeout), users (base, filter), groups (base, filter, name attribute) and the admin / viewer
groups (one per line, names or DNs). Empty fields use the defaults shown in them. Saving applies at once: new logins use the
new settings, logged-in LDAP users keep their session. The local `admin` account always keeps working, so a wrong setting
can't lock admins out.
- Fields set by `ELMO_LDAP_*` environment variables are read-only, with the variable's name (the bind password shows only
  that it is set); with `ELMO_LDAP_URL` set, LDAP is always on.
- The bind password is stored encrypted and never sent back to the page: an empty field keeps it, and removing the bind DN
  (anonymous search) removes it too.
- "Test connection": binds with the form values (not saved) and reads the user and group base.
- "Test user": logs a user in with the form values and shows their DN, the groups found and the roles they give, or why the
  login failed (user not found, wrong password, LDAP error).
- The status line shows whether LDAP login is on, why the saved settings are not usable, and warnings (no groups, certificate
  verification off).

API (admin): `GET` / `PUT /api/ldap/settings`, `POST /api/ldap/test`, `POST /api/ldap/test-user`.

### History (Settings > History)

The charts of the Performance, Indexing pressure and Ingest pages and the node drawer are stored on disk
(`ELMO_HISTORY_DB_PATH`, SQLite, its own file), per cluster, in three resolutions:
- full detail: every sample (each poll, 10s by default)
- 1-minute points: average and maximum of each value
- 5-minute points: average and maximum, rolled up from the 1-minute points

The rollups run once a minute (a minute is rolled up 20s after it ended). Per cluster, admins set how many days each is kept
(default 1 day full detail, then 1 day of 1-minute points, then 5 days of 5-minute points: 7 days in all) and whether rows
are compressed (zlib, default on; applies to rows written from then on). The 1-minute points cover the full detail time too
(kept full detail + 1-minute days), the 5-minute points all three. Older rows are deleted within a minute, also right after
the days are shortened, and the freed space is given back to the file system. Removing a cluster deletes its history.
New clusters get the "Defaults for new clusters" row when first polled. The table shows the rows and bytes stored per cluster
(hover: per resolution) and the size of the file.

Size: one row per node (pipeline) and point, 4 bytes per value (~170 values per node for performance; averages and maximums
double that). About 13 MB per node with the defaults uncompressed (full detail 6 MB, 1-minute 4 MB, 5-minute 3 MB);
compressed 2-3x smaller on a busy cluster, ~8x on an idle one.

The last 2 hours of full detail are also kept in memory (filled from the file after a restart). The range picker of the charts:
presets up to now (15 min to 7 days, live), or "Start time..." with a start and a length (1 to 24 hours; "Live" goes back).
The resolution follows the range: full detail up to 4 hours (while kept), 1-minute points up to 36 hours, 5-minute points
beyond, or the finer one is no longer kept for the start of the range. With 1-minute / 5-minute points the charts show the
average, or the maximum of each point ("Max", for short spikes). Live ranges over 2 hours add a point each minute (5 minutes).
API: `since` (after this time, appending), or `start` / `end` (a window, end 0 = now), `resolution` (-1 = by the range, 0, 60, 300);
`GET /api/history/settings` and `PUT /api/history/settings/{uuid|*}` (admin).

### Kubernetes (Settings > Kubernetes)

Admins only. The connections table lists the Kubernetes connections with their status; admins add, edit,
test and delete them: API server URL + ServiceAccount token (+ cluster CA), or an uploaded kubeconfig with a context picker.
The in-cluster connection has an on/off switch; the kubeconfig file from the configuration is shown read-only.
Below, the ECK `Elasticsearch` resources found (namespace, name, version, health, phase, nodes). Each resource is listed once,
recognised by its Kubernetes uid, with all the connections that reach it; when there are several, the add form asks which one to use.
Add opens the cluster form prefilled with the service URL and the ECK CA; authentication defaults to the read-only API key
(created on Add), or credentials can be entered as for any cluster. Clusters already added are marked "Added" and open on click.

### AI (Settings > AI) and Ask AI

Admins add LLM endpoints in Settings > AI: OpenAI-compatible (`<url>/chat/completions`: OpenAI, Azure OpenAI, Ollama, vLLM, LM Studio, LiteLLM...) or Anthropic (`/v1/messages`), with URL (empty = the provider's default), model, API key (optional, stored encrypted, never returned), max tokens per answer (empty = provider default; Anthropic 4096), "viewers can use it" (admins always can) and TLS verification. "Test" sends a tiny chat as a question would be sent; saving does not test. No usage limits.
Azure OpenAI / Foundry: URL `https://<resource>.openai.azure.com/openai/v1` (or `.services.ai.azure.com/openai/v1`), the deployment name as model.
Max tokens on OpenAI-compatible endpoints is sent as `max_tokens`; when the model refuses it (OpenAI reasoning models, Azure), the question is sent again with `max_completion_tokens`, and when that is refused too, the chat and the Test offer to remove Max tokens from the endpoint (admins).

"Ask AI" (shown when the user has an endpoint). The button in the top toolbar asks about the open page, or about the panel open over it (node drawer, shard explanation, pipeline, index); its tooltip says what it sends. It is disabled on pages without data to send (clusters, Settings, and for now Nodes, Indices, Shards, Ingest and Hot threads without a panel open):
- Health page, "What to look at first?": cluster health, the failed / unknown advisor checks (passed ones by name), the settings card, and a table of all nodes (CPU, load, heap, RAM, disk, rates, queues, rejections, indexing pressure, old GC, swap)
- Performance page, "Why is it slow?": fetched on click for the selected time range: current values per node, active thread pools and circuit breakers, each metric of the page as 10 averages over the range (cluster line plus the 3 highest nodes), and the node table
- Indexing pressure page, "Why are writes rejected?": fetched on click: tiers, the indexing nodes (use of the limit per stage, bottleneck, rejections per stage, heap, write thread pool), and the history of the selected range as 10 averages
- Tasks page, "What is the cluster busy with?": counts per action / node and the 50 longest running tasks with the page's filters
- Snapshots page, "Are the backups healthy?": SLM policies (last success / failure, failure details, retention), repositories, running snapshots, the newest 20 snapshots and every unsuccessful one of the newest 100
- Jobs page, "Are the transforms, ML jobs and CCR followers healthy?": transforms (state, reason, checkpoint, operations behind), ML jobs (state, reason, latest record, memory, datafeed) and CCR followers (state, leader, operations behind, errors); disabled while there are none
- ILM page, "Why are indices stuck in ILM?": ILM mode, counts per phase, the indices with a problem (100 at most; without problems the first 100 indices) with step, time in step, error and reason, and the policies in use with their phases and actions
- Pending tasks page: the counts per priority / kind and the 50 longest waiting
- Node drawer: the same as the performance page for one node over the drawer's time range, with the cluster totals and all nodes for comparison
- Shard explanation: the summarized allocation explain
- Pipeline panel (Ingest page): the pipeline's rates, its processors (docs, failures, time per doc, share of the time) and busiest nodes
- Index panel (Indices page): health, size, mapped fields against the limit, data stream, ILM explain, aliases, all index settings and the shards

Buttons next to single items: each busy node on the Hot threads page and the drawer's Hot threads tab, each failed / unknown advisor check, the shard explanation, the pipeline panel and the index panel.

"Add data" in the chat panel sends another page's data of the same cluster with the next question (loaded when picked, shown as a chip until sent, removable): Health, Performance (last 30 minutes), Indexing pressure (last 30 minutes), Pending tasks, Settings, Tasks (without persistent ones), Snapshots, Jobs, ILM. Each can be added once per question; a question that fails gets its added data back with it.

At most 200 nodes are listed (the rest is counted). A button opens a chat panel on the right with a preset question (editable) and the data sent with it (collapsed, "Data sent"); follow-up questions keep the conversation. The answer streams in, rendered as Markdown. Reasoning models' thinking (`reasoning_content` / `reasoning` from OpenAI-compatible servers such as llama.cpp, Jan, Ollama, vLLM) streams into a collapsed "Thinking..." section above the answer; it is not sent back with follow-up questions. A question that fails without an answer goes back into the question box, so Send asks it again. The whole conversation is sent with every question; nothing is stored, closing the panel (X or Esc) ends the chat. The data is cut after 60,000 characters.

Endpoints: `GET/POST /llm/endpoints`, `PUT/DELETE /llm/endpoints/{id}`, `POST /llm/endpoints/test` (admin), `GET /llm/available`, `POST /llm/chat` (`{endpoint_id, messages}`, answer streamed as JSON lines: `{"text"}` answer parts, `{"thinking"}` reasoning parts, `{"error"}` ends it on failure). The backend adds a short system prompt (Elasticsearch expert, Markdown answers).

### Cluster health page

Cluster health bar, health advisor and health details; the nodes are on their own page (see "Nodes page"). The page follows the cluster's node stats samples (see "Collector"); reading pauses while the browser tab is hidden. The header has the cluster's "Polling" toggle and the polling panel (tune icon). If a refresh fails, the last data stays visible with an "update failed" note.

The data comes from one backend endpoint (`GET /api/clusters/{uuid}/nodes/summary`), which prepares a compact summary per node (the UI only renders):
- health data from `GET _cluster/health`
- node data from `GET _nodes/stats/os,jvm,fs,indices,thread_pool,indexing_pressure,process,breaker` (indices only `indexing,search`, trimmed with `filter_path`), elected master from `GET _cat/master`
- version, CPU cores, compressed pointers, JVM version, Xms / Xmx and memory lock from `GET _nodes/os,jvm,process`. Static: fetched once, again only when the set of nodes changes.

Health bar: status, nodes (data nodes; opens the Nodes page), shards (primary / total), unassigned and relocating/initializing shards (only when > 0), cluster totals (CPU average, heap, RAM, disk, index/s, search/s).

Settings card (in the health details, `GET /api/clusters/{uuid}/settings`, collected, default every 5 minutes, from `GET _cluster/settings?include_defaults` and `GET _nodes/settings`), with a filter:
- cluster settings set through the API: persistent and transient value (transient marked: deprecated, lost on a full restart; a persistent value overridden by a transient one is struck through) and the value without it (the elasticsearch.yml value of the node that answered, else the built-in default)
- node settings set explicitly (elasticsearch.yml, `-E`): one row per setting with its value, or its values with the number of nodes (node names in the tooltip, "not set" for nodes without it). Settings that differ between nodes come first, highlighted, and are counted in the header; names, addresses and node attributes (`node.name`, `network.host`, `*.publish_host`, `node.attr.*`...) differ by nature and are not highlighted. Settings Elasticsearch adds itself (ML node attributes, transport types, `path.home`...) are hidden behind "Show N automatic".
- Elasticsearch does not report which node settings differ from its built-in defaults (the defaults it returns include the node's own elasticsearch.yml values), so all explicitly set ones are listed. Secure settings (keystore) are never returned.

The toolbar Ask AI of this page also sends the settings (API settings, node settings without the automatic ones).

#### Health advisor

A card under the health bar: the failed checks, most severe first (critical, warning, info), with a count per severity and the status of the Elasticsearch health report. "Show passed" lists the passed checks too (remembered in the browser). Click a check for its threshold, the affected nodes (click to open the node drawer), the affected items and a link to the Shards / Indices page. A check whose data is not available is shown as unknown with the reason.

Each check covers the whole cluster (fixed thresholds):

| Check | Threshold | Severity |
|---|---|---|
| Compressed oops off | oops off, or heap > 31 GB when unknown | warning |
| Swap on, memory not locked | swap > 0 and `bootstrap.memory_lock` off | warning |
| Xms different from Xmx | | warning |
| Low file descriptor limit | < 65,535 | warning |
| Mixed Elasticsearch / JVM versions | more than one | warning / info |
| Disk thresholds disabled | `threshold_enabled: false` | warning |
| Disk over the low / high / flood stage watermark | the cluster's watermarks (and max headroom), data nodes except frozen-only | warning / critical / critical |
| Shards near the cluster limit | > 80% / > 95% of `cluster.max_shards_per_node` x data nodes | warning / critical |
| Shards larger than 50 GB | primaries | warning |
| Data nodes near the shard limit | one data node over 80% of `cluster.max_shards_per_node` | warning |
| Too many primaries for the size | index with more than 1 primary, under 5 GB per primary on average | info |
| Empty indices | 0 documents, created over 7 days ago (not data stream write indices, not system) | info |
| ILM errors | indices in the ERROR step | warning |
| ILM not running | operation mode not RUNNING while indices are managed | warning |
| ILM step longer than 24h | same step > 24h, except `check-rollover-ready` and `complete` | warning |
| Fewer than 3 / even number of master-eligible nodes | | warning / info |
| Transient cluster settings | any | warning |
| Voting configuration exclusions | any | warning |
| Heap above 85% | at the last sample | warning |
| Rejections (write / search pools, indexing pressure) | > 0 since the last sample | warning |
| Circuit breaker trips | > 0 since the last sample | warning |
| Slow pending cluster tasks | oldest > 30s | warning |
| Certificates expiring | < 30 days / < 7 days or expired (`_ssl/certificates` of the answering node) | warning / critical |
| License expiring | < 30 days / < 7 days or expired (basic licenses do not expire) | warning / critical |
| SLM policy failing | the last failure is newer than the last success | warning |
| No successful SLM snapshot in 24h | last success > 24h ago (policies that succeeded at least once) | warning |
| SLM not running | operation mode not RUNNING while policies exist | warning |
| Legacy index templates | any `_template` except the built-in ones (name starting with a dot) | info |
| Failed transforms / ML jobs / CCR followers | state failed (CCR: a fatal error); no check for a feature the license does not include | warning |
| Elasticsearch health report indicators | red / yellow / unknown | critical / warning / info |

Data: the node stats, health, shards, indices, snapshots and jobs samples, plus the advisor data type (default every 5 minutes): `_health_report?verbose=false` (the light one meant for polling), `_cluster/settings` with the defaults it needs, the ILM data of the ILM page (explain of the managed indices, policies, status), `_ssl/certificates`, `_license`, the legacy templates (`_template`, names and index patterns only) and, at most every 10 minutes, the voting exclusions from the answering node's own cluster state (`_cluster/state/metadata?local`). "Health report details" asks `_health_report/<indicator>?verbose=true` for the indicators that are not green (on demand, again with each new advisor sample) and shows cause, action, affected resources and the docs link. The card is read again with each node stats update. Endpoints: `/advisor` (`refresh` fetches the advisor data again), `/advisor/health_details`.

The detailed health cards are in a collapsible "Health details" section, open when the page loads. The "License" card shows type, status, expiry date and days left. The full-width "TLS certificates" card is a table of the certificates of the node that answered (`_ssl/certificates`: every node can have its own): subject, source files, expiry date and days left, soonest expiry first, rows under 30 days in red; hover for issuer, serial and private key.

### Nodes page

The nodes are shown as tiles in a section per tier (default), as tiles in one grid sorted by name, or as a table, switched with an icon (remembered in the browser).  
Nodes can be filtered by name / IP and by tier (chips with node counts). Same data and refresh as the Health page (`/nodes/summary`).  
Flags: a node with heap above 85%, disk over the low / high / flood stage watermark (the cluster's own watermarks from the
advisor's settings, the defaults 85 / 90 / 95% until they are collected; data nodes only), rejections or circuit breaker trips
since the last sample gets a warning row per problem on its tile and a ⚠ in the table's flags column (the problems in its
tooltip). "Only flagged" shows just these nodes. The flags come with each node in `/nodes/summary` (`flags`: kind, level, text).

### Node drawer

Clicking a node (tile or table row on the Nodes page, a row of the Performance or Indexing Pressure table) opens a panel on the right with that node; the page stays usable, clicking another node switches the panel. Closed with the X, Esc, or when another cluster is opened. Only the open tab reads its data (collected in the background):
- Overview: system (CPU, load, RAM, disk, swap, uptime), JVM (heap, compressed oops, old GC) and load (indexing / search rates, write / search queues and rejections, indexing pressure)
- Performance: the charts of one metric group for this node
- Pools & breakers: all thread pools (active, queue, rejections/s) and circuit breakers (% of limit, trips/s) of the node, click a row for its charts
- Tasks: top-level tasks running on the node, longest first (max 100), persistent tasks hidden by default
- Shards: the shards on the node, largest first, with totals (count, primaries, docs, size, states)
- Hot threads: `GET _nodes/{id}/hot_threads` (idle threads ignored, 500 ms sampling), only when "Capture" is clicked; viewers within 5 s share one capture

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
- memory used / total: container usage / limit (cgroup) when the node runs with a memory limit, otherwise host RAM
- swap warning (only when swap is enabled)

The nodes table (AG Grid, sortable, resizable columns, one row per node) has: name (star for the elected master), tier, roles, IP, version (highlighted when it differs from most nodes), CPU % (cores), load 1m, heap / RAM / disk bars (disk with used / total), uptime, index/s, search/s, write queue, write rejections/s, indexing pressure %, indexing pressure rejections/s, old GC per minute and old GC ms/s. Rejections, a write queue, old GCs and pressure over 50% are shown in red.

### Performance page

Charts and current values per node to find performance problems and the node causing them. One `_nodes/stats` call per interval (default 10s, polled in the background unless it is off)
(`indices` limited to indexing, search, bulk, merge, refresh, flush and the caches, plus thread pools, JVM, breakers, fs, transport, http),
plus `_stats/indexing` (filtered to the primaries indexing total of all indices) for the primaries indexing rate.

Groups:
- Indexing: indexing rate (primaries + replicas) and the primaries rate (cluster level, about what the clients send), latency (ms per document), bulk rate and latency, write queue and rejections, refresh time, flushes
- Search: query / fetch rate and latency, search queue and rejections, open search contexts and scrolls
- Thread pools: overview of all pools (active, queue, rejections, node with the longest queue; click a row for its charts)
- JVM & GC: heap, young / old GC per second and time per second
- Merges & refresh: running merges, merge time, merge throttling, refresh and flush time
- Caches: query / request cache hit ratio (in the interval), evictions, fielddata size
- Circuit breakers: overview (highest use of the limit, trips; click a row for its charts)
- Disk & network: disk read / write MB/s and operations (Linux), transport traffic, open HTTP connections

Above the charts, one card per metric of the group with the cluster value now (sum, average or max of the nodes, as the cluster line) and the
average, low and high of the cluster line over the shown time range.

Rates, latencies and hit ratios are computed in the backend from the previous sample (ES timestamps). The charts show the top 5 / 10 / 20 nodes (highest value in the shown time range) or all nodes,
or one cluster line (sum, average or max depending on the metric), for the range of the range picker (see "History"). Below the charts, a sortable table with the current values per node.

History: filled while performance polling is on, stored on disk (see "History"); the last 2 hours also in the backend memory, compact (float32):
about 4 bytes per metric, node and sample, a 150-node cluster with ~180 metrics per node (most of them thread pools) takes ~80 MB for 2 hours at 10s.

### Ingest page

Ingest pipelines summed over all nodes, from `_nodes/stats/ingest` (collected, default every 30s; processors are left out of the polled answer with `filter_path`):
- cards: docs ingested per second, time per doc, failures per second, docs in flight (from the nodes' ingest totals: each document counted once), pipelines used / all, nodes that ran a pipeline / all nodes
- charts (range picker, see "History"): docs/s, time per doc and failures/s of the top 5 / 10 / 20 pipelines (highest value in the time range) or all used ones (a window with a start time: all pipelines with data then); history per pipeline while ingest polling is on
- table: one row per pipeline, busiest first: docs/s, ms per doc, failures/s, in flight (since the previous sample), docs, failed and ms per doc since the nodes started, bytes in / out per second (when it is the first pipeline of a document), nodes that ran it; search, "Used only" (on by default, remembered) hides the pipelines that have not run since their nodes started
- pipeline counts include pipelines called from other pipelines (pipeline processor), so the pipelines add up to more than the docs ingested
- click a pipeline: side panel with its numbers, its processors in order (asked on click: `_nodes/stats/ingest` with `filter_path` on that pipeline; docs, failures, ms per doc and share of the time, summed over the nodes since they started) and its busiest nodes (up to 50, from the polled data; click one for the node drawer). A processor's failures include those handled by `ignore_failure` / `on_failure`

### Indices page

Indices of the cluster (`GET _cat/indices` and `GET _data_stream`, hidden ones included, collected at the auto interval):
- cards: indices (system / hidden, closed), red / yellow, data streams, size of all copies and docs
- view "Indices" (one row per index, with its data stream) or "Data streams" (data streams as rows with totals over their matching backing indices, newest first when opened; other indices as they are), remembered in the browser
- "Hide system / hidden" (on by default): indices starting with a dot and hidden / system data streams; the `.ds-` backing indices of normal data streams stay
- "Write indices only": of each data stream only its write index (the newest backing index); indices outside data streams stay
- "Indexing / search rates" (off by default, remembered): adds the index rates data type (`_stats/indexing,search`, counters only, polled in the background unless it is off); indexing docs/s counts primaries, search queries/s all shard copies; the first refresh has no rates yet
- search (index or data stream name), health filter, sort by size / docs / indexing rate / search rate, first 100 / 500 / 1000 / 5000 (filtering, sorting and the limit are done by the backend on its sample)
- columns: health, name (write index tagged), data stream, status, primaries / replicas, docs, deleted docs, size, primaries size, rates, created
- click an index: panel with health / size, mapped fields against `index.mapping.total_fields.limit` (fields, objects, multi-fields and runtime fields counted from the mapping; red over 80%), its data stream, ILM (policy, phase / action / step, since when, failed step and its error), key settings, aliases, its shards (state, node, size), all settings. Settings, aliases, ILM explain and the mapping are asked on click; index row and shards come from the shared samples

### ILM page

Index lifecycle management of the cluster, from the advisor sample (default every 5 minutes): `*,.*/_ilm/explain?only_managed`, `_ilm/policy` (without the indices using them) and `_ilm/status`:
- banner when ILM is not RUNNING (no index moves to its next step)
- chips: ILM operation mode, managed indices, in the ERROR step, in the same step longer than 24h, indices per phase
- problems: the ERROR step, or the same step for more than 24h; `check-rollover-ready` (waiting for the rollover conditions) and `complete` (waiting for the next phase's min_age) wait by design and do not count
- indices: "Only problems" (on by default), index name search, phase and policy filters; policy, phase, action, step (failed step), time in the step, lifecycle age, retries; the error or waiting message under a problem row; problems first, then the longest in their step, at most 500 rows shown; click an index for the index panel
- policies: phases in lifecycle order with min_age and actions (all settings in the tooltip), indices using it (click: its indices), with a problem, modified; a policy that indices use but that does not exist is marked missing; unused policies hidden unless "Show unused"

If `_ilm/policy` or `_ilm/status` can not be read, the page shows a note and the rest still loads. The advisor's ILM checks use the same data. Endpoint: `/ilm`.

### Shards page

Shards of the cluster (`GET _cat/shards` and `GET _cat/recovery?active_only=true`, collected, default every 30s):
- cards: shards / primaries, unassigned (red when primaries are unassigned: data missing), initializing / relocating, active recoveries
- not started shards: unassigned primaries first, then unassigned replicas, initializing, relocating (at most 1000 listed, the counts cover all); unassigned reason (with what it means), how long, details; chips per unassigned reason filter the table
- active recoveries: type, stage, source → target node, bytes / files / translog progress, size, average speed, elapsed time
- all shards: the largest 100 / 500 / 1000 / 5000 (remembered) matching the search (index or node name), state and node filters; filtering is done by the backend on its sample, a relocating shard matches its target node too
- click a shard (in both tables): allocation explain (`GET _cluster/allocation/explain`) in a side panel, asked on click only (viewers within 5 s share one answer): state, unassigned info, can allocate / can stay / rebalancing verdicts, decision per node with nodes giving the same reasons grouped (explanations that differ per node, e.g. disk usage, are listed with their nodes), the full JSON answer

### Snapshots page

Snapshot data of the cluster (collected, default every 30 minutes; can be changed or turned off in the polling panel, then only loaded on refresh):
- SLM policies (`_slm/policy`, `_slm/status`): repository, schedule, last success / failure (how long ago; a failing policy is marked red with the failure details), next run, snapshots taken / failed / deleted, and the SLM operation mode
- running snapshots (`_snapshot/_status`): shards and bytes done, as a progress bar
- repositories (`_snapshot`): type and the non-sensitive settings (location, bucket, base path, client...)
- the newest 100 snapshots over all repositories (`_snapshot/*/*?sort=start_time&order=desc&size=100&index_names=false`): state, policy, start, duration, shards (failed ones in red)

Each part is read separately: a part that can not be read (e.g. a missing privilege: `read_slm` for SLM, `monitor_snapshot` for repositories and snapshots) shows a note and the others still load. The advisor's SLM checks use the same sample. Endpoint: `/snapshots`.

### Jobs page

Background jobs of the cluster (collected, default every 60 seconds; can be changed or turned off in the polling panel), failed ones first and marked red with their reason:
- transforms (`_transform/_all/_stats`): state, health, node, last checkpoint and its time, operations behind the source
- ML anomaly detection jobs (`_ml/anomaly_detectors/_stats`, `_ml/datafeeds/_stats`): state, node, latest record (how long ago), memory status, the datafeed and its state
- CCR follower indices (`_ccr/stats`, `_all/_ccr/info`): active / paused, remote cluster and leader index, operations behind the leader (summed over the shards), read errors and the fatal error

Sections without jobs are hidden. Each part is read separately: a part that can not be read (e.g. a missing privilege) shows a note and the others still load; a feature the license does not include (CCR and ML need a platinum or trial license) is left out silently. The `monitor` cluster privilege covers all of these. The advisor's "Failed transforms / ML jobs / CCR followers" checks use the same sample. Endpoint: `/jobs`.

### Tasks page

Running tasks of the cluster (`GET _tasks?detailed=true`, collected, default every 30s), longest running first:
- counts per action on top; click an action to show only it, again to hide it, again to reset (any combination of shown / hidden actions)
- "Hide persistent tasks" (on by default, remembered): tasks that run all the time (ML jobs / datafeeds, transforms, CCR, geoip downloader, health node: actions ending with `[c]`)
- filter by node, search (action, description, task ID), number of tasks shown (50 / 100 / 500 / 1000 longest, remembered in the browser)
- only top-level tasks in the table; their child tasks (e.g. the shard-level parts of a bulk, also on other nodes) open with the arrow in the first column
- columns: action, node, running time, start time, cancellable, description (the query, bulk size, reindex source, cut after 2000 characters), task ID
- a task whose parent already finished counts as top-level; up to 100 child tasks are listed per top-level task

### Hot threads page

The busiest threads of the chosen nodes (`GET _nodes/{ids}/hot_threads`, idle threads ignored, 500 ms sampling), captured only on "Capture", never polled. Opening the page captures the node with the highest CPU (nodes in the picker are sorted by CPU); any nodes or "All nodes" can be picked, and "Highest CPU" goes back to the default. The picker has a search box (name or IP); "Select all N matching" adds the nodes found, and picked nodes stay picked while the search hides them. The node filters of the Shards and Tasks pages and the policy filter of the ILM page have the same search box. Threads per node: 3 / 5 / 10 (shared with the node drawer, remembered in the browser). One collapsible panel per node: nodes with busy threads first and open, idle ones collapsed. Endpoint: `GET /api/clusters/{uuid}/hot_threads?nodes=<ids>&threads=` (empty `nodes` = all), split per node by the backend. The node drawer keeps its own Hot threads tab.

### Pending tasks page

Cluster state changes waiting for the elected master (`GET _cluster/pending_tasks`, collected, default every 30s): the count, how many are executing, the oldest wait and the count per priority; a table per kind of change (the source up to the first space or bracket: `create-index`, `put-mapping`, `shard-started`...) with the count and the oldest wait; and the 500 longest waiting tasks (wait, priority, kind, source cut after 1000 characters, insert order). The toolbar Ask AI sends the counts, the kinds and the 50 longest waiting.

### Indexing pressure page

One row per node (table, sorted by use of the limit), prepared in the backend from `_nodes/stats/indexing_pressure,jvm` (collected, default every 10s):
- summary: rejections/s (and how many nodes reject), the highest use of the limit (and the node), nodes over 50%
- used of limit (all indexing memory / `indexing_pressure.memory.limit`), coordinating + primary % (rejected at 100%), replica % (of 1.5 x the limit, rejected at 100%); orange from 50%, red from 80%
- where the memory is: coordinating / primary / replica split, and the bottleneck column (the stage holding the most memory, empty when idle; shares and bottleneck computed in the backend)
- rejections per second (since the previous sample) and since the node started, heap
- "Only nodes that index data" (on by default, remembered): hot, content and generic data nodes (they receive new writes), plus any other node that did indexing work in the last 5 minutes (e.g. coordinating nodes receiving bulks); hides idle warm, cold, frozen, master, ML and coordinating-only nodes
- tier table (following the toggle, so usually hot, content and coordinating): nodes, highest use of the limit (and the node), average use, memory split and bottleneck of the tier, rejections/s (and rejecting nodes), highest heap. Click a tier to show only its nodes in the node table and the charts, again to show all
- history charts (range picker, see "History"): use of the limit, rejections/s, coordinating / primary / replica memory; the busiest 5 / 10 / 20 nodes or all, or one line per tier (highest use of the limit, sums for the others), of the nodes in the cluster now. Collected while indexing pressure polling is on (5 metrics per node)
- a collapsible explanation of what indexing pressure is and what to look at

The background below is the original analysis the page is based on.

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
