#!/usr/bin/env bash
# Shows the reviewer login on your screen, to pass on privately.
cd "$(dirname "$0")/../.."
source deploy/cloudrun/settings.sh
url=$(gc run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)' 2>/dev/null || true)
echo "Address:  ${url:-not deployed yet}"
echo "User:     $REVIEWER_USER"
echo "Password: $(gc secrets versions access latest --secret reviewer-password)"
