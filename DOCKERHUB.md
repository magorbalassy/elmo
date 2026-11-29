# Elmo - Elastic Monitor

Elmo is a web UI for teams that look after many Elasticsearch clusters, including large ones (100+ nodes).
Add your clusters once, then everyone on the team can see them in one place: health with an advisor, performance charts,
indexing pressure, ingest pipelines, indices, shards, snapshots, tasks and hot threads, with Ask AI to chat about any page
with an LLM. It is read-only and supports Elasticsearch 9 and 8.

Source code, issues and the Helm chart: [github.com/magorbalassy/elmo](https://github.com/magorbalassy/elmo)

## Quick start

1. Create the secret key once and save it in a file (only if the file does not exist yet). Keep this file: the key
   encrypts the stored cluster credentials, and with a different key they can't be decrypted anymore.

   ```bash
   [ -f elmo.env ] || echo "ELMO_SECRET_KEY=$(openssl rand -base64 32)" > elmo.env
   ```

2. Start the container with that file:

   ```bash
   docker run -d --name elmo -p 8000:8000 --env-file elmo.env -v elmo-data:/data {{IMAGE}}:latest
   ```

3. Open `http://<host>:8000` and log in with `admin` / `admin`. You have to change the password at the first login.
   Then add your clusters on the Clusters page (admins only).

For upgrades, pull the new image and start it again with the same `elmo.env` and `elmo-data` volume.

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

## Docker Compose

Create the `.env` file next to `docker-compose.yml` once, and keep it:

```bash
[ -f .env ] || echo "ELMO_SECRET_KEY=$(openssl rand -base64 32)" > .env
```

```yaml
services:
  elmo:
    image: {{IMAGE}}:latest
    ports:
      - "8000:8000"
    environment:
      ELMO_SECRET_KEY: ${ELMO_SECRET_KEY}   # from .env
    volumes:
      - elmo-data:/data
    restart: unless-stopped
volumes:
  elmo-data:
```

## Data

Users, clusters, sessions and settings are stored in a SQLite database at `/data/elmo.db`, the chart history in
`/data/elmo-history.db` (7 days by default, adjustable per cluster in Settings > History, about 13 MB per node uncompressed).
Mount a volume on `/data` so they survive container restarts and upgrades. The database schema is upgraded automatically at start.

## Environment variables

| Variable | Description |
|---|---|
| `ELMO_SECRET_KEY` | Required. Encrypts the stored cluster credentials, e.g. `openssl rand -base64 32`. Keep it stable. |
| `ELMO_DB_PATH` | SQLite database file, default in the image: `/data/elmo.db`. |
| `ELMO_HISTORY_DB_PATH` | SQLite file of the chart history, default: `elmo-history.db` next to `ELMO_DB_PATH`. |
| `ELMO_CORS_ORIGINS` | Comma separated origins allowed for cross-origin calls. Not needed normally: the UI is served by the same container. |
| `ELMO_DEV` | `1` allows starting without `ELMO_SECRET_KEY` (insecure key, for a quick test only). |
| `ELMO_PORT` | Port the container listens on, default `8000`. |
| `ELMO_SSL_CERTFILE` / `ELMO_SSL_KEYFILE` | Certificate (with the chain) and private key in PEM: serve HTTPS. Both or neither. |
| `ELMO_SSL_KEYFILE_PASSWORD` | Password of the private key, if it has one. |

### HTTPS

Mount the certificate and key and point the variables to them (the port stays 8000 unless `ELMO_PORT` is set):

```bash
docker run -d --name elmo -p 8443:8443 --env-file elmo.env -e ELMO_PORT=8443 \
  -e ELMO_SSL_CERTFILE=/tls/fullchain.pem -e ELMO_SSL_KEYFILE=/tls/privkey.pem \
  -v /etc/elmo/tls:/tls:ro -v elmo-data:/data {{IMAGE}}:latest
```

Or put a reverse proxy (nginx, Caddy, ...) with the certificate in front of port 8000. In Kubernetes, use the chart's Ingress.

### LDAP login

Admins set up LDAP in Settings > LDAP, with "Test connection" and "Test user" buttons, or with these variables
(LDAP is on when `ELMO_LDAP_URL` is set). A variable that is set wins over the page and its field is read-only there.
The local `admin` account keeps working as a fallback.

| Variable | Description |
|---|---|
| `ELMO_LDAP_URL` | e.g. `ldaps://ldap.example.com:636`. Must be `ldaps://`. |
| `ELMO_LDAP_BIND_DN` / `ELMO_LDAP_BIND_PASSWORD` | Service account used to search users and groups. Empty: anonymous search. |
| `ELMO_LDAP_USER_BASE` | Required. Base DN of the user search, e.g. `ou=people,dc=example,dc=com`. |
| `ELMO_LDAP_USER_FILTER` | Default `(uid={username})`. |
| `ELMO_LDAP_GROUP_BASE` | Base DN of the group search, default: `ELMO_LDAP_USER_BASE`. |
| `ELMO_LDAP_GROUP_FILTER` | Default `(\|(member={user_dn})(uniqueMember={user_dn})(memberUid={username}))`. |
| `ELMO_LDAP_GROUP_NAME_ATTR` | Group name attribute, default `cn`. |
| `ELMO_LDAP_ADMIN_GROUPS` | Groups (names or DNs, separated by `;`) that get the `admin` role: they can add, edit and delete clusters. |
| `ELMO_LDAP_VIEWER_GROUPS` | Groups (names or DNs, separated by `;`) that get the `viewer` role: they can see everything. |
| `ELMO_LDAP_CA_CERT` | CA bundle file to verify the LDAP server certificate, default: system CAs. (The page takes pasted PEM.) |
| `ELMO_LDAP_VERIFY` | `false` turns off certificate verification (insecure). |
| `ELMO_LDAP_TIMEOUT` | Seconds, default `10`. |

Users who are in none of the configured groups can't log in.

## Kubernetes

The Helm chart sets up one replica with a persistent volume on `/data` and a generated `ELMO_SECRET_KEY` Secret:

```bash
helm install elmo oci://ghcr.io/magorbalassy/charts/elmo -n elmo --create-namespace
kubectl -n elmo port-forward svc/elmo 8000:8000
```

Its values (LDAP, ingress, ECK discovery, storage) are described in the repository. Without the chart: run one replica,
with a persistent volume on `/data` and `ELMO_SECRET_KEY` from a Secret; each replica polls the clusters on its own,
so more than one is not supported yet. The container listens on port 8000.

### ECK discovery

Admins add Kubernetes connections on the Kubernetes page: an API server URL with a ServiceAccount token (and the cluster CA),
or an uploaded kubeconfig (token or embedded client certificate users only). Elmo then lists the Elasticsearch clusters run by
Elastic Cloud on Kubernetes (ECK) and adds them with one click, by default with a read-only API key it creates.
The connection needs `get`/`list` on `elasticsearches.elasticsearch.k8s.elastic.co` and `get` on `secrets` (ECK CA and the
`elastic` user secret, used once to create the API key). Running in Kubernetes, Elmo offers its own cluster automatically
when the pod's service account has these rights.

## Tags

- `latest`: the newest release
- `0.2.23`: a fixed release
- `0.2`: the newest `0.2.x` release
- `edge`: the newest build of the main branch, not released yet
