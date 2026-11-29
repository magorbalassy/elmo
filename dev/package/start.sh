#!/usr/bin/env bash
# Start Elmo from the release package: creates a Python venv on the first run (and again when
# requirements.txt changes), then runs the backend, which serves the UI as well.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

if ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
  echo "Python 3.11 or newer is required ($PYTHON is $("$PYTHON" --version 2>&1))" >&2
  exit 1
fi

if [ ! -x venv/bin/python ]; then
  echo "Creating Python venv..."
  "$PYTHON" -m venv venv
fi
if [ ! -f venv/.installed ] || [ requirements.txt -nt venv/.installed ]; then
  echo "Installing dependencies..."
  venv/bin/pip install -q --upgrade pip
  venv/bin/pip install -q -r requirements.txt
  touch venv/.installed
fi

# Saved settings (ELMO_SECRET_KEY, ...) from elmo.env next to this script
if [ -f elmo.env ]; then
  set -a
  . ./elmo.env
  set +a
fi

echo "Elmo $(cat VERSION)"
# serve.py reads ELMO_HOST / ELMO_PORT and, for HTTPS, ELMO_SSL_CERTFILE / ELMO_SSL_KEYFILE
exec venv/bin/python serve.py
