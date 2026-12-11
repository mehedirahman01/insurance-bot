#!/usr/bin/env bash
# Runs Docker Compose for the hosted chat with its settings, e.g. ./deploy/compose.sh ps
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f .env.production ]]; then
  echo "No .env.production here. Create it first: ./deploy/configure.sh" >&2
  exit 1
fi
exec docker compose --env-file .env.production -f compose.prod.yaml "$@"
