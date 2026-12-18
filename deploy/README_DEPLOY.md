# Cloud Deployment Guide (Cloud Run + Neon + Upstash + Vercel)

## 1. PostgreSQL + pgvector (Neon or Supabase)
1. Create a PostgreSQL 16 database on [Neon](https://neon.tech) or [Supabase](https://supabase.com).
2. Enable `pgvector` once:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```
3. Export your pooled connection string as `DATABASE_URL` (e.g. `postgresql://user:pass@ep-xxx.us-east-1.aws.neon.tech/rta?sslmode=require`).
4. Seed tables and 18 runbooks locally or during backend startup (`AUTO_SEED_ON_STARTUP=true`):
   ```bash
   python -m app.db.seed
   ```

## 2. Upstash Redis
1. Create a serverless Redis database on [Upstash](https://upstash.com).
2. Copy the TLS URL (`rediss://default:<token>@<endpoint>.upstash.io:6379`) as `REDIS_URL`.

## 3. Backend Container on GCP Cloud Run
Run `deploy/deploy_cloudrun.ps1` (or the equivalent `gcloud run deploy` command):
```bash
gcloud run deploy rta-backend \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars "LLM_MODE=auto,AUTO_SEED_ON_STARTUP=true,LANGCHAIN_TRACING_V2=true,LANGCHAIN_PROJECT=rta-triage-copilot" \
  --set-secrets "DATABASE_URL=RTA_DATABASE_URL:latest,REDIS_URL=RTA_REDIS_URL:latest,GEMINI_API_KEY=RTA_GEMINI_API_KEY:latest,LANGSMITH_API_KEY=RTA_LANGSMITH_API_KEY:latest"
```
Note: `backend/Dockerfile` is at `backend/Dockerfile`; copy or pass `--dockerfile` via Cloud Build (`cloudbuild.yaml` or `--source`). After deployment, copy the Cloud Run URL (e.g. `https://rta-backend-xxxx-uc.a.run.app`) and set `CORS_ORIGINS` to your Vercel domain.

## 4. TypeScript Operator Console on Vercel
1. Import the repository in Vercel with Root Directory set to `frontend`.
2. Framework Preset: `Vite` (`npm run build`, output `dist`).
3. Add Environment Variable:
   - `VITE_API_BASE_URL=https://rta-backend-xxxx-uc.a.run.app`
4. Deploy. `frontend/vercel.json` handles SPA client-side rewrites.
