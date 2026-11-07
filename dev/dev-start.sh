#!/bin/bash
set -e

cd "$(dirname "$0")"

echo "Starting Node dev container for elmo-ui-mat..."

# Ensure elmo-ui-mat folder exists
if [ ! -d "../elmo-ui-mat" ]; then
    echo "Creating elmo-ui-mat folder..."
    mkdir -p ../elmo-ui-mat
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
echo "Your code in ../elmo-ui-mat is mounted to /workspace in the container"
echo "node_modules stays in the container (not synced to host)"
echo ""
