#!/usr/bin/env bash
# Builds the image with Cloud Build and deploys it to Cloud Run. Run again to redeploy.
#   LIVE_ANSWERS=1 ./deploy/cloudrun/deploy.sh    lets Claude answer (needs the anthropic-api-key secret)
#   LOGIN=app ./deploy/cloudrun/deploy.sh         asks for the reviewer login (default: public, no login)
cd "$(dirname "$0")/../.."
source deploy/cloudrun/settings.sh
LIVE_ANSWERS=${LIVE_ANSWERS:-0}
DAILY_CALLS=${DAILY_CALLS:-50}
LOGIN=${LOGIN:-none}
tag=${IMAGE_TAG:+$IMAGE:$IMAGE_TAG}   # IMAGE_TAG=... deploys an image that was already built

number=$(gc projects describe "$GCP_PROJECT" --format 'value(projectNumber)')
host="$SERVICE-$number.$REGION.run.app"   # Cloud Run's stable address for this service

if [[ -z "$tag" ]]; then
tag="$IMAGE:$(date +%Y%m%d-%H%M%S)"
gc builds submit --config deploy/cloudrun/cloudbuild.yaml --substitutions "_IMAGE=$tag" \
  --service-account "projects/$GCP_PROJECT/serviceAccounts/$BUILDER_EMAIL" .
fi

secrets="DATABASE_URL=database-url:latest"
[[ "$LOGIN" == app ]] && secrets+=",REVIEWER_PASSWORD=reviewer-password:latest"
if [[ "$LIVE_ANSWERS" == 1 ]]; then
  gc secrets describe anthropic-api-key >/dev/null 2>&1 ||
    { echo "Create the anthropic-api-key secret first: ./deploy/cloudrun/set-api-key.sh" >&2; exit 1; }
  secrets+=",ANTHROPIC_API_KEY=anthropic-api-key:latest"
fi

gc run deploy "$SERVICE" --image "$tag" --region "$REGION" --service-account "$RUNNER_EMAIL" \
  --allow-unauthenticated \
  --cpu 1 --memory 2Gi --cpu-boost --concurrency 4 --timeout 120 \
  --min-instances 0 --max-instances 1 \
  --set-env-vars "INSURANCE_BOT_PUBLIC_HOST=$host,INSURANCE_BOT_LIVE=$LIVE_ANSWERS,INSURANCE_BOT_LOGIN=$LOGIN,REVIEWER_USER=$REVIEWER_USER,INSURANCE_BOT_WEB_USAGE_PATH=postgres,INSURANCE_BOT_WEB_DAILY_CALLS=$DAILY_CALLS,INSURANCE_BOT_DEMO_MODEL=claude-haiku-5-5" \
  --set-secrets "$secrets"   # replaces all secrets, so a public deploy drops the password
echo "Deployed: https://$host (live answers: $LIVE_ANSWERS)"
