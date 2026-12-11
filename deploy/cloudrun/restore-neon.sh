#!/usr/bin/env bash
# Loads data/backup/insurance_bot.dump into the Neon database once and checks the counts.
# The connection string is read from Secret Manager and never printed.
cd "$(dirname "$0")/../.."
source deploy/cloudrun/settings.sh
dump=${1:-data/backup/insurance_bot.dump}
[[ -f "$dump" ]] || { echo "No dump at $dump. Make it with ./deploy/dump.sh" >&2; exit 1; }
DATABASE_URL=$(gc secrets versions access latest --secret database-url)
export DATABASE_URL
[[ "$DATABASE_URL" != *-pooler.* ]] || { echo "Use Neon's direct address (Connection pooling off), not -pooler." >&2; exit 1; }
tools=pgvector/pgvector:0.8.7-pg17   # PostgreSQL 17 client tools, as on Neon
sql() { docker run --rm -i -e DATABASE_URL "$tools" psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -At -F' ' -c "$1"; }

if [[ $(sql "SELECT to_regclass('public.passages') IS NOT NULL") == t ]]; then
  echo "Neon already has an index; nothing was changed." >&2; exit 1
fi
sql "CREATE EXTENSION IF NOT EXISTS vector" >/dev/null
docker run --rm -i -e DATABASE_URL "$tools" sh -c \
  'pg_restore --no-owner --no-privileges --no-comments --exit-on-error --dbname="$DATABASE_URL"' < "$dump"
read -r passages pages vectors < <(sql \
  "SELECT count(*), count(DISTINCT final_url), (SELECT count(*) FROM passage_embeddings) FROM passages")
size=$(sql "SELECT pg_size_pretty(pg_database_size(current_database()))")
echo "Restored: $passages passages, $pages pages, $vectors vectors, database $size."
[[ $passages == 5893 && $pages == 1366 && $vectors == "$passages" ]] ||
  { echo "Expected 5893 passages, 1366 pages and one vector per passage." >&2; exit 1; }
echo "Counts match the index on the Mac."
