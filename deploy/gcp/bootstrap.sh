#!/usr/bin/env bash
# One-time, idempotent Google Cloud setup for ChipSutra (deploy/gcp/README.md).
# Creates only free-tier or pay-per-use resources; nothing here runs while idle.
#
#   PROJECT_ID=my-project BUDGET=500 ./deploy/gcp/bootstrap.sh
#
# Secret values are generated in a pipe straight into Secret Manager and are
# never printed.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-us-central1}"
REPO="${REPO:-chipsutra}"
DB_ID="${DB_ID:-chipsutra}"
BUDGET="${BUDGET:-}"
[ -n "$PROJECT_ID" ] || { echo "set PROJECT_ID" >&2; exit 1; }

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
DATA_BUCKET="gs://chipsutra-data-${PROJECT_NUMBER}"
SOURCE_BUCKET="gs://${PROJECT_ID}_cloudbuild"
API_SA="chipsutra-api@${PROJECT_ID}.iam.gserviceaccount.com"
LLM_SA="chipsutra-llm@${PROJECT_ID}.iam.gserviceaccount.com"
DEPLOYER_SA="chipsutra-deployer@${PROJECT_ID}.iam.gserviceaccount.com"
gc() { gcloud --project "$PROJECT_ID" --quiet "$@"; }
step() { printf '\n== %s\n' "$*"; }

step "APIs"
gc services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com storage.googleapis.com firestore.googleapis.com \
  firebase.googleapis.com firebasehosting.googleapis.com monitoring.googleapis.com \
  logging.googleapis.com billingbudgets.googleapis.com cloudresourcemanager.googleapis.com

step "Service accounts"
for sa in chipsutra-api:"ChipSutra API runtime" chipsutra-llm:"ChipSutra LLM runtime" \
          chipsutra-deployer:"ChipSutra Cloud Build deployer"; do
  name="${sa%%:*}"
  gc iam service-accounts describe "${name}@${PROJECT_ID}.iam.gserviceaccount.com" >/dev/null 2>&1 \
    || gc iam service-accounts create "$name" --display-name="${sa#*:}"
done

step "Artifact Registry ($REGION/$REPO) with a cleanup policy"
gc artifacts repositories describe "$REPO" --location="$REGION" >/dev/null 2>&1 \
  || gc artifacts repositories create "$REPO" --location="$REGION" --repository-format=docker \
       --description="ChipSutra images"
policy="$(mktemp)"
cat >"$policy" <<'JSON'
[
  {"name": "keep-two-newest", "action": {"type": "Keep"}, "mostRecentVersions": {"keepCount": 2}},
  {"name": "keep-latest-tag", "action": {"type": "Keep"},
   "condition": {"tagState": "tagged", "tagPrefixes": ["latest"]}},
  {"name": "delete-older", "action": {"type": "Delete"},
   "condition": {"tagState": "any", "olderThan": "86400s"}}
]
JSON
gc artifacts repositories set-cleanup-policies "$REPO" --location="$REGION" --policy="$policy" --no-dry-run >/dev/null
rm -f "$policy"

step "Buckets"
gc storage buckets describe "$DATA_BUCKET" >/dev/null 2>&1 \
  || gc storage buckets create "$DATA_BUCKET" --location="$REGION" \
       --uniform-bucket-level-access --public-access-prevention
gc storage buckets describe "$SOURCE_BUCKET" >/dev/null 2>&1 \
  || gc storage buckets create "$SOURCE_BUCKET" --location="$REGION" \
       --uniform-bucket-level-access --public-access-prevention --soft-delete-duration=0
lifecycle="$(mktemp)"
echo '{"rule": [{"action": {"type": "Delete"}, "condition": {"age": 7}}]}' >"$lifecycle"
gc storage buckets update "$SOURCE_BUCKET" --lifecycle-file="$lifecycle" >/dev/null
rm -f "$lifecycle"

step "Firestore (MongoDB compatibility, free tier: first database in the project)"
gc firestore databases describe --database="$DB_ID" >/dev/null 2>&1 \
  || gc firestore databases create --database="$DB_ID" --location="$REGION" --edition=enterprise
DB_UID="$(gc firestore databases describe --database="$DB_ID" --format='value(uid)')"
MONGO_URL="mongodb://${DB_UID}.${REGION}.firestore.goog:443/${DB_ID}?loadBalanced=true&tls=true&retryWrites=false&authMechanism=MONGODB-OIDC&authMechanismProperties=ENVIRONMENT:gcp,TOKEN_RESOURCE:FIRESTORE"

step "Secrets"
put_secret() {  # name, generator command; creates only when missing
  if ! gc secrets describe "$1" >/dev/null 2>&1; then
    gc secrets create "$1" --replication-policy=automatic >/dev/null
    eval "$2" | gc secrets versions add "$1" --data-file=- >/dev/null
    echo "created $1"
  fi
}
put_secret chipsutra-jwt-secret "openssl rand -hex 32 | tr -d '\n'"
put_secret chipsutra-admin-password "openssl rand -base64 24 | tr -d '\n'"
put_secret chipsutra-mongo-url "printf '%s' \"\$MONGO_URL\""

step "IAM (least privilege)"
proj_role() { gc projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$1" --role="$2" \
  --condition=None >/dev/null; }
proj_role "$API_SA" roles/datastore.user
proj_role "$API_SA" roles/datastore.indexAdmin
proj_role "$DEPLOYER_SA" roles/run.admin
proj_role "$DEPLOYER_SA" roles/logging.logWriter
proj_role "$DEPLOYER_SA" roles/firebasehosting.admin
gc storage buckets add-iam-policy-binding "$DATA_BUCKET" --member="serviceAccount:$API_SA" \
  --role=roles/storage.objectAdmin >/dev/null
gc storage buckets add-iam-policy-binding "$SOURCE_BUCKET" --member="serviceAccount:$DEPLOYER_SA" \
  --role=roles/storage.objectViewer >/dev/null
gc artifacts repositories add-iam-policy-binding "$REPO" --location="$REGION" \
  --member="serviceAccount:$DEPLOYER_SA" --role=roles/artifactregistry.writer >/dev/null
for s in chipsutra-jwt-secret chipsutra-admin-password chipsutra-mongo-url; do
  gc secrets add-iam-policy-binding "$s" --member="serviceAccount:$API_SA" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done
for sa in "$API_SA" "$LLM_SA"; do
  gc iam service-accounts add-iam-policy-binding "$sa" --member="serviceAccount:$DEPLOYER_SA" \
    --role=roles/iam.serviceAccountUser >/dev/null
done

if [ -n "$BUDGET" ]; then
  step "Budget alert ($BUDGET in the billing account currency; emails billing admins at 50/90/100%)"
  BILLING="$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingAccountName)')"
  BILLING="${BILLING#billingAccounts/}"
  CURRENCY="$(gcloud billing accounts describe "$BILLING" --format='value(currencyCode)')"
  if ! gcloud billing budgets list --billing-account="$BILLING" --format='value(displayName)' \
       | grep -qx "chipsutra-${PROJECT_ID}"; then
    gcloud billing budgets create --billing-account="$BILLING" --display-name="chipsutra-${PROJECT_ID}" \
      --budget-amount="${BUDGET}${CURRENCY}" --filter-projects="projects/${PROJECT_ID}" \
      --threshold-rule=percent=0.5 --threshold-rule=percent=0.9 --threshold-rule=percent=1.0 >/dev/null
  fi
fi

step "Done"
echo "project=$PROJECT_ID region=$REGION"
echo "next: gcloud builds submit --config deploy/gcp/cloudbuild-llm.yaml --region $REGION --gcs-source-staging-dir $SOURCE_BUCKET/source ."
