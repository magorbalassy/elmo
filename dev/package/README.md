# Elmo release package

Backend + built UI, ready to run. Needs Python 3.11+ (no Node, no build). Linux / macOS.

## Start

```bash
export ELMO_SECRET_KEY="$(openssl rand -base64 32)"   # keep it: it encrypts the stored cluster credentials
export ELMO_DB_PATH=/var/lib/elmo/elmo.db              # optional, default: elmo.db in this folder
./start.sh
```

The first start creates a Python venv in `venv/` and installs the dependencies (needs access to PyPI).
Then open `http://<host>:8000` and log in with `admin` / `admin` (the password has to be changed at the first login).

## Environment variables

| Variable | Default | |
|---|---|---|
| `ELMO_SECRET_KEY` | (required) | Encryption key for cluster credentials. Without it the backend refuses to start (or set `ELMO_DEV=1` for a quick test, insecure). |
| `ELMO_DB_PATH` | `elmo.db` | SQLite database (users, clusters, sessions, polling settings). |
| `ELMO_HOST` / `ELMO_PORT` | `0.0.0.0` / `8000` | Listen address of `start.sh`. |
| `ELMO_SSL_CERTFILE` / `ELMO_SSL_KEYFILE` | (none) | Certificate (with the chain) and private key in PEM: serve HTTPS. Both or neither. |
| `ELMO_SSL_KEYFILE_PASSWORD` | (none) | Password of the private key, if it has one. |
| `ELMO_CORS_ORIGINS` | (none) | Only needed when the UI is served from another origin. |
| `ELMO_LDAP_*` | (off) | LDAP login, see the project README. |
| `PYTHON` | `python3` | Python used to create the venv. |

## HTTPS

```bash
export ELMO_SSL_CERTFILE=/etc/elmo/tls/fullchain.pem
export ELMO_SSL_KEYFILE=/etc/elmo/tls/privkey.pem
export ELMO_PORT=8443   # optional, the port stays 8000 otherwise
./start.sh
```

Or put a reverse proxy (nginx, Caddy, ...) with the certificate in front, see the project README.

## Upgrade

Unzip the new version next to the old one and start it with the same `ELMO_SECRET_KEY` and database.
With the default database location, copy `elmo.db` from the old folder first (better: set `ELMO_DB_PATH` outside the folder).
The database schema is upgraded automatically at start.
