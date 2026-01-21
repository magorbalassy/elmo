#!/bin/sh
set -eu

# Fix node_modules volume ownership
mkdir -p /workspace/node_modules
chown -R 1000:1000 /workspace/node_modules

# Fix mounted folders ownership
chown -R 1000:1000 /workspace 2>/dev/null || true
chown -R 1000:1000 /backend 2>/dev/null || true

# Drop to uid:gid 1000:1000 (node user)
exec su-exec 1000:1000 "$@"