#!/usr/bin/env bash
# Stores an Anthropic API key for the hosted chat (typing is hidden). Use a key made only for
# this demo, with a spending limit in the Claude Console. Then: LIVE_ANSWERS=1 ./deploy/cloudrun/deploy.sh
cd "$(dirname "$0")/../.."
source deploy/cloudrun/settings.sh
read -rsp "Anthropic API key: " key; echo
[[ -n "$key" ]] || exit 1
if gc secrets describe anthropic-api-key >/dev/null 2>&1; then
  printf '%s' "$key" | gc secrets versions add anthropic-api-key --data-file=- >/dev/null
else
  printf '%s' "$key" | gc secrets create anthropic-api-key --replication-policy automatic --data-file=- >/dev/null
fi
gc secrets add-iam-policy-binding anthropic-api-key --member "serviceAccount:$RUNNER_EMAIL" \
  --role roles/secretmanager.secretAccessor >/dev/null
echo "Saved secret anthropic-api-key."
