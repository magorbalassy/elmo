#!/usr/bin/env bash
# Build the release zip: backend + built UI + start script, no tests / dev files.
# Usage: dev/package.sh <version>   (UI must be built: cd elmo-ui-mat && npm run build)
# Output: dist/elmo-<version>.zip (repo root)
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="${1:?usage: dev/package.sh <version>}"
UI_BUILD=elmo-ui-mat/dist/elmo-ui-mat/browser
NAME="elmo-$VERSION"
STAGE="dist/$NAME"

[ -f "$UI_BUILD/index.html" ] || { echo "UI not built ($UI_BUILD missing): cd elmo-ui-mat && npm run build" >&2; exit 1; }
[ ! -e "$STAGE" ] && [ ! -e "dist/$NAME.zip" ] || { echo "dist/$NAME(.zip) already exists" >&2; exit 1; }

mkdir -p "$STAGE"
cp backend/*.py backend/requirements.txt "$STAGE/"
cp -r "$UI_BUILD" "$STAGE/ui"
cp dev/package/start.sh dev/package/README.md "$STAGE/"
chmod +x "$STAGE/start.sh"
echo "$VERSION" > "$STAGE/VERSION"

(cd dist && zip -qr "$NAME.zip" "$NAME")
echo "dist/$NAME.zip"
