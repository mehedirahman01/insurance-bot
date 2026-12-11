# Shared settings for the Cloud Run scripts. Override any of them before running a script,
# e.g. GCP_PROJECT=my-project ./deploy/cloudrun/deploy.sh
set -euo pipefail
GCP_PROJECT=${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}
[[ -n "$GCP_PROJECT" ]] || { echo "Set GCP_PROJECT or run: gcloud config set project YOUR-PROJECT-ID" >&2; exit 1; }
REGION=${REGION:-europe-west1}          # Belgium, a Tier 1 (cheapest) Cloud Run region
SERVICE=${SERVICE:-insurance-bot}
REPOSITORY=${REPOSITORY:-insurance-bot}
RUNNER=${RUNNER:-insurance-bot-run}     # the service account the app runs as
BUILDER=${BUILDER:-insurance-bot-build} # the service account Cloud Build runs as
REVIEWER_USER=${REVIEWER_USER:-reviewer}
IMAGE="$REGION-docker.pkg.dev/$GCP_PROJECT/$REPOSITORY/app"
RUNNER_EMAIL="$RUNNER@$GCP_PROJECT.iam.gserviceaccount.com"
BUILDER_EMAIL="$BUILDER@$GCP_PROJECT.iam.gserviceaccount.com"
gc() { gcloud --project "$GCP_PROJECT" --quiet "$@"; }
