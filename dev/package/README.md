# Elmo release package

Backend + built UI, ready to run. Needs Python 3.11+ (no Node, no build). Linux / macOS.

## Start

1. Create the secret key once and save it in `elmo.env` in this folder (only if the file does not exist yet).
   Keep this file: the key encrypts the stored cluster credentials, and with a different key they can't be decrypted anymore.

   ```bash
   [ -f elmo.env ] || echo "ELMO_SECRET_KEY=$(openssl rand -base64 32)" > elmo.env
   ```

2. Start. `start.sh` reads `elmo.env`; other settings (see below) can go in the same file, e.g. `ELMO_DB_PATH=/var/lib/elmo/elmo.db`
   (default: `elmo.db` in this folder).

   ```bash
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

Add to `elmo.env` and start again:

```bash
ELMO_SSL_CERTFILE=/etc/elmo/tls/fullchain.pem
ELMO_SSL_KEYFILE=/etc/elmo/tls/privkey.pem
ELMO_PORT=8443   # optional, the port stays 8000 otherwise
```

Or put a reverse proxy (nginx, Caddy, ...) with the certificate in front, see the project README.

## Upgrade

Unzip the new version next to the old one, copy `elmo.env` from the old folder (same `ELMO_SECRET_KEY`), and start it.
With the default database location, copy `elmo.db` from the old folder too (better: set `ELMO_DB_PATH` outside the folder).
The database schema is upgraded automatically at start.
