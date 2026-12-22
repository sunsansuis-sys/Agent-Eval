#!/usr/bin/env bash
# Clean up all agent_eval agent containers (e.g. after a crash or interrupted batch run).
# Usage: bash scripts/cleanup_containers.sh

set -euo pipefail

containers=$(docker ps -aq --filter "label=app=agent_eval")

if [ -z "$containers" ]; then
    echo "No agent_eval containers found."
    exit 0
fi

count=$(echo "$containers" | wc -l)
echo "$containers" | xargs docker rm -f
echo "Done. Removed $count agent_eval container(s)."
