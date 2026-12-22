# ChipSutra on Google Cloud (free-tier Phase 1)

This directory deploys ChipSutra onto Google Cloud using free-tier and scale-to-zero services (`min-instances=0`, `max-instances=1`).

## Architecture

| Service | Platform | Exposure | Purpose |
| --- | --- | --- | --- |
| `chipsutra-web` | Cloud Run (`frontend/Dockerfile`, nginx, 256 MiB) | Public | React SPA |
| `chipsutra-api` | Cloud Run (`backend/Dockerfile`, 2 vCPU, 4 GiB, gen2) | Public | FastAPI + Verilator + GCS volume mount |
| `chipsutra-llm` | Cloud Run (`deploy/gcp/llm.Dockerfile`, `cpu` target, 4 vCPU, 8 GiB) | Private (`roles/run.invoker` for `chipsutra-api` SA only) | Ollama with `chipsutra-vlsi:3b` baked in |
| Database | Firestore (Enterprise, MongoDB compatibility, free tier) | Project IAM (`MONGODB-OIDC`) | First DB in project uses the free tier |
| Storage | Cloud Storage bucket (`us-central1`) mounted via GCSFuse | `chipsutra-api` SA | `STORAGE_MODE=local`, `STORAGE_LOCAL_PATH=/data/storage` |
| Secrets | Secret Manager | `chipsutra-api` SA | `JWT_SECRET`, `ADMIN_PASSWORD`, `MONGO_URL` |
| Registry | Artifact Registry (`us-central1/chipsutra`) | `chipsutra-deployer` SA | Cleanup policy keeps 2 newest versions + `latest` |

## Security note (Phase 1)

`chipsutra-api` runs Verilator inside the API container (`CHIPSUTRA_SANDBOX=off`), and that container holds runtime secrets. Keep `CHIPSUTRA_SIGNUP_ALLOWLIST` restricted to trusted owners until an isolated, secret-free simulation worker exists (Phase 3).

## One-time setup

```bash
PROJECT_ID=<your-project-id> BUDGET=500 bash deploy/gcp/bootstrap.sh
```

`bootstrap.sh` is idempotent and never prints secret values. It creates APIs, least-privilege service accounts, Artifact Registry with a cleanup policy, GCS buckets, the Firestore database, Secret Manager secrets, IAM bindings, and a monthly budget alert (emails at 50% / 90% / 100%).

`chipsutra-api` needs both `roles/datastore.user` (data) and `roles/datastore.indexAdmin` (creating MongoDB indexes on startup). Firestore caches IAM changes for up to 5 minutes.

## Build and deploy

All three services deploy with Cloud Build (2,500 free `e2-standard-2` build-minutes/month):

```bash
# 1. Private CPU LLM (Ollama pinned via toolchain.json / ARG OLLAMA_VERSION)
gcloud builds submit --config deploy/gcp/cloudbuild-llm.yaml --region us-central1 \
  --gcs-source-staging-dir gs://<PROJECT_ID>_cloudbuild/source .

# 2. API (pass the chipsutra-llm URL from step 1)
gcloud builds submit --config deploy/gcp/cloudbuild-api.yaml --region us-central1 \
  --gcs-source-staging-dir gs://<PROJECT_ID>_cloudbuild/source \
  --substitutions _LLM_URL=https://chipsutra-llm-<hash>.us-central1.run.app .

# 3. Frontend (pass the chipsutra-api URL from step 2)
gcloud builds submit --config deploy/gcp/cloudbuild-web.yaml --region us-central1 \
  --gcs-source-staging-dir gs://<PROJECT_ID>_cloudbuild/source \
  --substitutions _API_URL=https://chipsutra-api-<hash>.us-central1.run.app .
```

After the first frontend deploy, update `CORS_ORIGINS` and `FRONTEND_URL` on `chipsutra-api` to match the `chipsutra-web` URLs.

## Reading the generated admin password

Run this in your own terminal (do not paste the output into logs or chat):

```bash
gcloud secrets versions access latest --secret chipsutra-admin-password --project <PROJECT_ID>
```

## Optional GPU LLM test session (billable)

The 3B CPU service is the free-tier default. A 7B L4 GPU service is **billable** (instance-based billing, plus up to 10 min idle after the last request). Only deploy it for explicit test sessions and delete the service afterwards:

```bash
gcloud builds submit --config deploy/gcp/cloudbuild-llm.yaml --region us-central1 \
  --gcs-source-staging-dir gs://<PROJECT_ID>_cloudbuild/source \
  --substitutions _MODEL_TAG=7b,_TARGET=gpu,_SERVICE=chipsutra-llm-gpu .
```

## GitHub Actions auto-deploy (Workload Identity Federation)

`.github/workflows/deploy-cloudrun.yml` deploys changed services automatically after `ChipSutra Community CI` passes on `main` (or on manual dispatch), with zero service-account key files.

```bash
PROJECT_ID=<your-project-id> GITHUB_REPO=sriharshaduppalli/ChipSutra bash deploy/gcp/setup-wif.sh
```

Then set the three printed values as GitHub Actions repository variables (`GCP_PROJECT_ID`, `GCP_WIF_PROVIDER`, `GCP_DEPLOYER_SA`).

## Firebase Hosting (optional)

`firebase.json` at the repo root is also provided if you prefer Firebase Hosting over the `chipsutra-web` Cloud Run nginx container.
