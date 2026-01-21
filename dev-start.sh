#!/bin/bash
set -e

cd "$(dirname "$0")"

echo "Starting Node dev container for elmo-ui..."

# Ensure elmo-ui folder exists
if [ ! -d "elmo-ui" ]; then
    echo "Creating elmo-ui folder..."
    mkdir -p elmo-ui
fi

# Start the dev container
docker-compose -f docker-compose.dev.yml up -d

echo ""
echo "✓ Dev container started!"
echo ""
echo "Available commands:"
echo "  • Enter shell:    docker exec -it elmo-ui-dev sh"
echo "  • View logs:      docker-compose -f docker-compose.dev.yml logs -f"
echo "  • Stop:           docker-compose -f docker-compose.dev.yml down"
echo ""
echo "Your code in ./elmo-ui is mounted to /workspace in the container"
echo "node_modules stays in the container (not synced to host)"
echo ""
