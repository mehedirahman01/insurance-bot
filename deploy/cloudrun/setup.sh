#!/usr/bin/env bash
# One-time setup in your Google Cloud project: APIs, image registry, service account, secrets.
# Asks for the Neon connection string (hidden) and creates a random reviewer password.
# Nothing secret is printed or put on a command line.
cd "$(dirname "$0")/../.."
source deploy/cloudrun/settings.sh

echo "Project $GCP_PROJECT, region $REGION"
gc services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  secretmanager.googleapis.com
gc artifacts repositories describe "$REPOSITORY" --location "$REGION" >/dev/null 2>&1 ||
  gc artifacts repositories create "$REPOSITORY" --location "$REGION" --repository-format docker \
    --description "Insurance Bot images"
# Keep only the two newest images, so storage stays near the free 0.5 GB.
gc artifacts repositories set-cleanup-policies "$REPOSITORY" --location "$REGION" \
  --policy deploy/cloudrun/cleanup-policy.json
gc iam service-accounts describe "$RUNNER_EMAIL" >/dev/null 2>&1 ||
  gc iam service-accounts create "$RUNNER" --display-name "Insurance Bot on Cloud Run"
# Cloud Build runs as its own account that may only read the uploaded source, push images and log.
gc iam service-accounts describe "$BUILDER_EMAIL" >/dev/null 2>&1 ||
  { gc iam service-accounts create "$BUILDER" --display-name "Insurance Bot image builds"; sleep 20; }
for role in roles/storage.objectViewer roles/artifactregistry.writer roles/logging.logWriter; do
  gc projects add-iam-policy-binding "$GCP_PROJECT" --member "serviceAccount:$BUILDER_EMAIL" \
    --role "$role" --condition None >/dev/null
done

secret() {  # name, value on stdin; the runner may read it, nobody else gets new rights
  if gc secrets describe "$1" >/dev/null 2>&1; then
    gc secrets versions add "$1" --data-file=- >/dev/null
  else
    gc secrets create "$1" --replication-policy automatic --data-file=- >/dev/null
  fi
  gc secrets add-iam-policy-binding "$1" --member "serviceAccount:$RUNNER_EMAIL" \
    --role roles/secretmanager.secretAccessor >/dev/null
  echo "Saved secret $1"
}

if ! gc secrets describe reviewer-password >/dev/null 2>&1; then
  openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 20 | secret reviewer-password
fi
if ! gc secrets describe database-url >/dev/null 2>&1; then
  if [[ ! -t 0 ]]; then echo "Run this in a terminal to enter the Neon connection string." >&2; exit 1; fi
  read -rsp "Neon connection string (postgresql://..., typing is hidden): " url; echo
  [[ "$url" == postgresql://* || "$url" == postgres://* ]] || { echo "That is not a postgresql:// URL." >&2; exit 1; }
  # The pooled address (-pooler) can carry one client's session settings over to the next;
  # pg_restore's empty search_path would then break the app. Use the direct address.
  url=${url/-pooler./.}
  printf '%s' "$url" | secret database-url
fi
echo
echo "Done. Reviewer user: $REVIEWER_USER. To see the password (on your screen only):"
echo "  ./deploy/cloudrun/reviewer-login.sh"
