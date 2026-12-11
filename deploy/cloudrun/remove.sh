#!/usr/bin/env bash
# Deletes everything the Cloud Run scripts created. The Neon project is deleted in Neon's console.
cd "$(dirname "$0")/../.."
source deploy/cloudrun/settings.sh
read -rp "Delete the $SERVICE service, its images, secrets and service account in $GCP_PROJECT? [y/N] " ok
[[ "$ok" == y ]] || exit 1
gc run services delete "$SERVICE" --region "$REGION" || true
gc artifacts repositories delete "$REPOSITORY" --location "$REGION" || true
for s in database-url reviewer-password anthropic-api-key; do gc secrets delete "$s" 2>/dev/null || true; done
gc iam service-accounts delete "$RUNNER_EMAIL" || true
gc iam service-accounts delete "$BUILDER_EMAIL" || true
echo "Removed. Cloud Build logs and its source bucket (gs://${GCP_PROJECT}_cloudbuild) hold only the build files;"
echo "delete the bucket in the console if you like, or shut down the whole project."
