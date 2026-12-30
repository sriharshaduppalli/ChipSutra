#!/usr/bin/env bash
# One-time, idempotent Workload Identity Federation setup so GitHub Actions on
# `main` can trigger Cloud Build deploys without any service-account key files.
#
#   PROJECT_ID=<YOUR_GCP_PROJECT_ID> REPO=sriharshaduppalli/ChipSutra bash deploy/gcp/setup-wif.sh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
GITHUB_REPO="${GITHUB_REPO:-sriharshaduppalli/ChipSutra}"
POOL_ID="${POOL_ID:-github-actions}"
PROVIDER_ID="${PROVIDER_ID:-github-oidc}"
DEPLOYER_SA="chipsutra-deployer@${PROJECT_ID}.iam.gserviceaccount.com"
SOURCE_BUCKET="gs://${PROJECT_ID}_cloudbuild"
[ -n "$PROJECT_ID" ] || { echo "set PROJECT_ID" >&2; exit 1; }

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
gc() { gcloud --project "$PROJECT_ID" --quiet "$@"; }

echo "== Enabling iamcredentials + sts"
gc services enable iamcredentials.googleapis.com sts.googleapis.com

echo "== Workload Identity Pool ($POOL_ID)"
gc iam workload-identity-pools describe "$POOL_ID" --location=global >/dev/null 2>&1 \
  || gc iam workload-identity-pools create "$POOL_ID" --location=global \
       --display-name="GitHub Actions"

echo "== OIDC Provider ($PROVIDER_ID, restricted to $GITHUB_REPO on main)"
gc iam workload-identity-pools providers describe "$PROVIDER_ID" \
  --location=global --workload-identity-pool="$POOL_ID" >/dev/null 2>&1 \
  || gc iam workload-identity-pools providers create-oidc "$PROVIDER_ID" \
       --location=global \
       --workload-identity-pool="$POOL_ID" \
       --display-name="GitHub OIDC" \
       --issuer-uri="https://token.actions.githubusercontent.com" \
       --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
       --attribute-condition="assertion.repository == '${GITHUB_REPO}' && assertion.ref == 'refs/heads/main'"

echo "== Allowing $GITHUB_REPO (main) to impersonate $DEPLOYER_SA"
gc iam service-accounts add-iam-policy-binding "$DEPLOYER_SA" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/attribute.repository/${GITHUB_REPO}" >/dev/null

echo "== Allowing $DEPLOYER_SA to submit Cloud Builds and stage source"
gc projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${DEPLOYER_SA}" \
  --role="roles/cloudbuild.builds.editor" \
  --condition=None >/dev/null
gc projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${DEPLOYER_SA}" \
  --role="roles/serviceusage.serviceUsageConsumer" \
  --condition=None >/dev/null
gc storage buckets add-iam-policy-binding "$SOURCE_BUCKET" \
  --member="serviceAccount:${DEPLOYER_SA}" \
  --role="roles/storage.objectAdmin" >/dev/null
gc storage buckets add-iam-policy-binding "$SOURCE_BUCKET" \
  --member="serviceAccount:${DEPLOYER_SA}" \
  --role="roles/storage.legacyBucketReader" >/dev/null
gc iam service-accounts add-iam-policy-binding "$DEPLOYER_SA" \
  --member="serviceAccount:${DEPLOYER_SA}" \
  --role="roles/iam.serviceAccountUser" >/dev/null

WIF_PROVIDER="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/providers/${PROVIDER_ID}"
echo
echo "Set these GitHub Actions repository variables:"
echo "  GCP_PROJECT_ID=$PROJECT_ID"
echo "  GCP_WIF_PROVIDER=$WIF_PROVIDER"
echo "  GCP_DEPLOYER_SA=$DEPLOYER_SA"
