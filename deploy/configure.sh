#!/usr/bin/env bash
# Creates .env.production on the server: site address, API key, database password and the
# reviewer login. Prints the reviewer password once, so you can share it privately.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -e .env.production ]]; then
  echo ".env.production already exists. To start over, delete it first: rm .env.production" >&2
  exit 1
fi

read -rp "Site address without https:// (e.g. insurance-bot.duckdns.org): " site
read -rp "Reviewer user name [reviewer]: " user
user=${user:-reviewer}
read -rsp "Anthropic API key (typing is hidden; Enter to add it later): " key
echo
if [[ ! "$site" =~ ^[a-z0-9.-]+\.[a-z]{2,}$ ]]; then
  echo "The address '$site' doesn't look right. Use lower-case letters, e.g. insurance-bot.duckdns.org" >&2
  exit 1
fi

db_password=$(openssl rand -hex 24)
reviewer_password=$(openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 20)
hash=$(docker run --rm caddy:2 caddy hash-password --plaintext "$reviewer_password")

umask 077   # only you can read the file
cat > .env.production <<EOF
# Settings of the hosted chat. Never commit or share this file.
SITE_HOST=$site
ANTHROPIC_API_KEY='$key'
LIVE_ANSWERS=1
DAILY_CALLS=50
ANSWER_MODEL=claude-haiku-5-5

POSTGRES_USER=insurance_bot
POSTGRES_PASSWORD=$db_password
POSTGRES_DB=insurance_bot

REVIEWER_USER=$user
REVIEWER_HASH='$hash'
EOF

echo
echo "Saved .env.production. Reviewer login, shown only now:"
echo "  user:     $user"
echo "  password: $reviewer_password"
echo "Share it privately. To change it later, delete .env.production and run this again."
