#!/usr/bin/env bash
# On your Mac: saves the local TK index (from compose.yaml) as one file for the server.
#   ./deploy/dump.sh            -> data/backup/insurance_bot.dump
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/backup
out=data/backup/insurance_bot.dump
docker compose exec -T postgres sh -c \
  'pg_dump --format=custom --no-owner --dbname="$POSTGRES_DB" --username="$POSTGRES_USER"' > "$out.tmp"
mv "$out.tmp" "$out"
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F" " -c \
  "SELECT count(*), count(DISTINCT final_url), (SELECT count(*) FROM passage_embeddings) FROM passages"' |
  { read -r passages pages vectors
    echo "Saved $out ($(du -h "$out" | cut -f1)): $passages passages, $pages pages, $vectors vectors."; }
shasum -a 256 "$out"
