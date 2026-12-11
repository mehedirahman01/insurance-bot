#!/usr/bin/env bash
# On the server: loads the dump into the private database once, then checks the counts.
#   ./deploy/restore.sh [data/backup/insurance_bot.dump]
set -euo pipefail
cd "$(dirname "$0")/.."
dump=${1:-data/backup/insurance_bot.dump}
compose=./deploy/compose.sh
[[ -f "$dump" ]] || { echo "No dump at $dump. Copy it to the server first (docs/deployment.md)." >&2; exit 1; }

$compose up -d --wait postgres
sql() { $compose exec -T postgres sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -At -F' ' -c \"$1\""; }
if [[ $(sql "SELECT to_regclass('public.passages') IS NOT NULL") == t ]]; then
  echo "The database already has an index; nothing was changed." >&2
  exit 1
fi
$compose exec -T postgres sh -c \
  'pg_restore --no-owner --exit-on-error --username="$POSTGRES_USER" --dbname="$POSTGRES_DB"' < "$dump"
read -r passages pages vectors < <(sql \
  "SELECT count(*), count(DISTINCT final_url), (SELECT count(*) FROM passage_embeddings) FROM passages")
echo "Restored: $passages passages, $pages pages, $vectors vectors."
EXPECTED_PASSAGES=${EXPECTED_PASSAGES:-5893} EXPECTED_PAGES=${EXPECTED_PAGES:-1366}
if [[ $passages != "$EXPECTED_PASSAGES" || $pages != "$EXPECTED_PAGES" || $vectors != "$passages" ]]; then
  echo "Expected $EXPECTED_PASSAGES passages, $EXPECTED_PAGES pages and one vector per passage." >&2
  exit 1
fi
echo "Counts match the index on the Mac."
