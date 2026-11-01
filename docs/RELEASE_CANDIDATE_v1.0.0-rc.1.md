# OmniCut Platform Release Candidate Specification

**Release Version:** `v1.0.0-rc.1`  
**Status:** Validated Release Candidate  
**Date:** November 1, 2026  
**Commit Baseline:** `4279bde` + Phase 15 Hardened Configurations  

---

## 1. Release Overview

OmniCut `v1.0.0-rc.1` represents the production-ready milestone for the AI-powered video editing platform. It consolidates all features developed across Phases 1 through 15:
- **Core Non-Destructive Editing Engine:** Multitrack sequencing, ripple edits, keyframes, transitions, and audio mixing.
- **Multimodal AI Video Intelligence:** Speech transcription, multi-speaker diarization, scene boundary detection, and natural language editing copilot (Gemini / GPT-4o).
- **Emerging Market & African Localization:** Afrobeats/Nollywood templates, multi-language caption rendering (Yorùbá, Hausa, Igbo, Swahili, Pidgin), and regional payment gateways (Paystack, Flutterwave).
- **Production Infrastructure:** Zero-trust HS256 JWT auth, rate limiting, pooled PostgreSQL with Alembic async migrations, Redis Celery queues with AOF persistence, and S3/Cloudflare R2 storage abstraction with $0 egress bandwidth fees.

---

## 2. Container Images & Build Instructions

### 2.1 Backend API Service (`omnicut-api`)
```bash
# Build the production FastAPI multi-stage non-root container
docker build -t omnicut-api:v1.0.0-rc.1 -f docker/Dockerfile.api .

# Run standalone container locally
docker run -d --name omnicut-api -p 8000:8000 --env-file .env omnicut-api:v1.0.0-rc.1
```

### 2.2 Background Render Worker (`omnicut-render-worker`)
```bash
# Build the dedicated FFmpeg rendering worker container
docker build -t omnicut-render-worker:v1.0.0-rc.1 -f docker/Dockerfile.worker .

# Run worker container attached to Redis and PostgreSQL
docker run -d --name omnicut-worker --env-file .env omnicut-render-worker:v1.0.0-rc.1
```

### 2.3 Next.js Frontend (`omnicut-web`)
```bash
# Build the multi-stage Next.js production container
docker build -t omnicut-web:v1.0.0-rc.1 \
  --build-arg NEXT_PUBLIC_API_URL=https://api.omnicut.africa/api/v1 \
  -f docker/Dockerfile.web .

# Run web container
docker run -d --name omnicut-web -p 3000:3000 omnicut-web:v1.0.0-rc.1
```

---

## 3. Production Service Startup Commands

| Service | Execution Command | Health Check Probe |
|---|---|---|
| **API Backend** | `uvicorn apps.api.src.main:app --host 0.0.0.0 --port 8000 --workers 2` | `curl -f http://localhost:8000/health` |
| **Render Worker** | `celery -A apps.worker.src.celery_app.celery_app worker --loglevel=info -Q ingest,render,analyze --concurrency=2` | `python3 -c "from apps.worker.src.celery_app import celery_app; exit(0 if celery_app.control.ping() else 1)"` |
| **Web Frontend** | `npm --prefix apps/web run start` (or `next start -p 3000`) | `curl -f http://localhost:3000/` |
| **DB Migrations** | `alembic upgrade head` | `alembic current` |

---

## 4. Database Migration & Rollback Procedures

### 4.1 Production Migration Execution
```bash
# 1. Take snapshot of existing database before applying schema changes
python3 scripts/backup_manager.py backup

# 2. Apply all pending migrations forward
alembic upgrade head

# 3. Confirm migration head version
alembic current
```

### 4.2 Migration Rollback Strategy
```bash
# Roll back the most recent migration revision
alembic downgrade -1

# Roll back completely to base schema (if aborting fresh deployment)
alembic downgrade base

# In case of catastrophic migration failure, restore from verified snapshot
python3 scripts/backup_manager.py restore --file /path/to/backup.sql.gz
```

---

## 5. Environment Variables Checklist

Ensure the following variables are configured in the production environment secret manager (e.g., Render Dashboard or AWS Secrets Manager) before boot:

- [ ] `ENVIRONMENT=production`
- [ ] `REQUIRE_AUTH=true`
- [ ] `SECRET_KEY` (Min 32 random characters: `python3 -c "import secrets; print(secrets.token_hex(32))"`)
- [ ] `DATABASE_URL=postgresql+asyncpg://<user>:<password>@<host>:5432/<dbname>`
- [ ] `REDIS_URL=redis://:<password>@<host>:6379/0`
- [ ] `ENABLE_CELERY=true`
- [ ] `USE_LOCAL_STORAGE_FALLBACK=false`
- [ ] `S3_ENDPOINT_URL=https://<account_id>.r2.cloudflarestorage.com` (or AWS S3)
- [ ] `S3_ACCESS_KEY=<r2_access_key>`
- [ ] `S3_SECRET_KEY=<r2_secret_key>`
- [ ] `S3_BUCKET_NAME=omnicut-production-media`
- [ ] `AI_PROVIDER=gemini`
- [ ] `GEMINI_API_KEY=<live_gemini_api_key>`
- [ ] `PAYSTACK_SECRET_KEY=sk_live_...`
- [ ] `PAYMENT_WEBHOOK_SECRET=<webhook_signature_secret>`
- [ ] `CORS_ORIGINS=https://app.omnicut.africa,https://omnicut.africa`
- [ ] `NEXT_PUBLIC_API_URL=https://api.omnicut.africa/api/v1`

---

## 6. Known Limitations & Operational Considerations

1. **Direct Video Upload Size Ceiling:** Hardcoded ceiling is 2 GB (`MAX_UPLOAD_SIZE_BYTES=2147483648`). Files larger than 2 GB must use the chunked upload API (`/api/v1/assets/upload-chunk`).
2. **Single-Node Worker Concurrency:** Default concurrency is 2 simultaneous renders per worker node. Exceeding 2 simultaneous renders per node on a 2-vCPU instance increases transcode latency due to CPU time-slicing. Scale worker nodes horizontally to increase capacity.
3. **External AI Rate Limits:** Gemini API quotas depend on Google Cloud account tier. If the Gemini quota is exceeded, the API cleanly falls back with a descriptive disclaimer without blocking manual editing or FFmpeg rendering.
4. **Browser Canvas Limits:** Very long timelines ($>45$ minutes) on mobile browsers with under 3 GB RAM can experience tab memory pressure during high-zoom timeline scrubbing. Desktop Chrome/Edge/Firefox operates without issue.

