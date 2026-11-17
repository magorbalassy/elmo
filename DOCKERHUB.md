# Elmo - Elastic Monitor

Elmo is a web UI for teams that look after many Elasticsearch clusters, including large ones (150+ nodes).
Add your clusters once, then everyone on the team can see them in one place: health, performance charts,
indexing pressure, ingest pipelines, indices, shards and tasks. It is read-only and supports Elasticsearch 9.

## Quick start

1. Create the secret key once and save it in a file. Keep this file: the key encrypts the stored cluster credentials,
   and with a different key they can't be decrypted anymore.

   ```bash
   echo "ELMO_SECRET_KEY=$(openssl rand -base64 32)" > elmo.env
   ```

2. Start the container with that file:

   ```bash
   docker run -d --name elmo -p 8000:8000 --env-file elmo.env -v elmo-data:/data {{IMAGE}}:latest
   ```

3. Open `http://<host>:8000` and log in with `admin` / `admin`. You have to change the password at the first login.
   Then add your clusters on the Clusters page (admins only).

For upgrades, pull the new image and start it again with the same `elmo.env` and `elmo-data` volume.

## Docker Compose

Create the `.env` file next to `docker-compose.yml` once, and keep it:

```bash
echo "ELMO_SECRET_KEY=$(openssl rand -base64 32)" > .env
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

Users, clusters, sessions and polling settings are stored in a SQLite database at `/data/elmo.db`. Mount a volume on `/data` so they survive container restarts and upgrades.
The database schema is upgraded automatically at start.

The metric history for the charts (last 2 hours) is kept in memory and is lost on a restart.

## Environment variables

| Variable | Description |
|---|---|
| `ELMO_SECRET_KEY` | Required. Encrypts the stored cluster credentials, e.g. `openssl rand -base64 32`. Keep it stable. |
| `ELMO_DB_PATH` | SQLite database file, default in the image: `/data/elmo.db`. |
| `ELMO_CORS_ORIGINS` | Comma separated origins allowed for cross-origin calls. Not needed normally: the UI is served by the same container. |
| `ELMO_DEV` | `1` allows starting without `ELMO_SECRET_KEY` (insecure key, for a quick test only). |

### LDAP login

LDAP is turned on when `ELMO_LDAP_URL` is set. The local `admin` account keeps working as a fallback.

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
| `ELMO_LDAP_CA_CERT` | CA bundle to verify the LDAP server certificate, default: system CAs. |
| `ELMO_LDAP_VERIFY` | `false` turns off certificate verification (insecure). |
| `ELMO_LDAP_TIMEOUT` | Seconds, default `10`. |

Users who are in none of the configured groups can't log in.

## Kubernetes

Run one replica, with a persistent volume on `/data` and `ELMO_SECRET_KEY` from a Secret. Each replica polls the clusters on its own and has its own history, so more than one replica is not supported yet.
The container listens on port 8000.

### ECK discovery

Admins add Kubernetes connections on the Kubernetes page: an API server URL with a ServiceAccount token (and the cluster CA),
or an uploaded kubeconfig (token or embedded client certificate users only). Elmo then lists the Elasticsearch clusters run by
Elastic Cloud on Kubernetes (ECK) and adds them with one click, by default with a read-only API key it creates.
The connection needs `get`/`list` on `elasticsearches.elasticsearch.k8s.elastic.co` and `get` on `secrets` (ECK CA and the
`elastic` user secret, used once to create the API key). Running in Kubernetes, Elmo offers its own cluster automatically
when the pod's service account has these rights.

## Tags

- `latest`: the newest release
- `0.2.9`: a fixed release
- `0.2`: the newest `0.2.x` release
- `edge`: the newest build of the main branch, not released yet
