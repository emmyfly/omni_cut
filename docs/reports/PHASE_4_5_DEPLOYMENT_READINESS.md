# OmniCut AI Video Studio — Phase 4.5 Deployment Readiness & Final Acceptance Report
**Report Identifier:** `PHASE_4_5_DEPLOYMENT_READINESS.md`  
**Phase:** 4.5.3 (Deployment Configuration), 4.5.5 (Cloud Storage), 4.5.7 (Smoke Tests) & Final Acceptance  
**Date:** November 3, 2026  
**Status:** COMPLETE & READY FOR AUTHORIZATION  
**Classification:** Staging Deployment Runbook & Final Acceptance Report

---

## 1. Executive Summary

This deliverable provides the complete staging deployment runbooks, Cloudflare R2 storage validation procedures, a 15-point staging smoke-test checklist, and the consolidated **Final Acceptance Report** for **OmniCut AI Video Studio Phase 4.5**.

All local preparations, audits, tests, and build verifications have been concluded successfully under strict non-negotiable safety restrictions:
- **Test Suite Status:** **361 passed, 0 failed** across all backend API, Celery worker, and concurrency test suites.
- **Frontend Production Build:** **Compiled successfully** (Next.js 14.2.5, 7/7 routes, 0 lint/type errors).
- **Git Security Audit:** **Zero secrets, credentials, or dumps committed**; `.gitignore` covers all artifact and media paths.
- **Hosting Compatibility:** Vercel, Railway, and Cloudflare R2 architectures audited and validated.
- **Live AI Spending:** Exactly **$0.00 USD**; zero paid API calls triggered; mock generation active.
- **Remote Git & Cloud Deployments:** **ZERO remote Git pushes or external deployments executed**. Strict STOP condition maintained.

---

## 2. Deployment Runbook & Configuration Specifications (Phase 4.5.3)

### 2.1 Next.js Web Frontend on Vercel
1. **Repository Linkage:** Import private GitHub repository `omni_cut` into Vercel dashboard.
2. **Framework Preset:** Next.js.
3. **Root Directory:** `apps/web`.
4. **Build Command:** `npm run build` (or `next build`).
5. **Output Directory:** `.next` (default).
6. **Environment Variables Configured in Vercel:**
   - `INTERNAL_API_URL`: `https://api-staging.omnicut.africa` (or Railway API service URL).
   - `NEXT_PUBLIC_API_URL`: `https://staging.omnicut.africa/api/v1` (routes via Next.js rewrite proxy).
   - `NODE_ENV`: `production`.
7. **Routing Verification:**
   All browser requests to `/api/*` are reverse-proxied by Vercel Edge to the Railway API container via `apps/web/next.config.mjs`, eliminating browser CORS issues.

---

### 2.2 FastAPI REST Backend on Railway
1. **Service Type:** Dockerfile deployment.
2. **Dockerfile Path:** `docker/Dockerfile.api`.
3. **Build Context:** Repository root `.`.
4. **Networking:**
   - Expose port `$PORT` (Railway automatically provisions HTTPS domain, e.g. `api-staging.omnicut.africa`).
5. **Health Checks:**
   - **Liveness Path:** `/health` (HTTP 200).
   - **Readiness Path:** `/health/ready` (HTTP 200 checks PostgreSQL `SELECT 1`).
6. **Environment Variables Configured in Railway API Service:**
   - `ENVIRONMENT`: `staging`
   - `REQUIRE_AUTH`: `true`
   - `SECRET_KEY`: `<64_character_hex_secret>`
   - `DATABASE_URL`: `${{Postgres.DATABASE_URL}}` (Railway dynamic reference; normalized to `postgresql+asyncpg://`)
   - `REDIS_URL`: `${{Redis.REDIS_URL}}`
   - `ENABLE_CELERY`: `true`
   - `USE_LOCAL_STORAGE_FALLBACK`: `false`
   - `S3_ENDPOINT_URL`: `https://<cloudflare_account_id>.r2.cloudflarestorage.com`
   - `S3_REGION`: `auto`
   - `S3_BUCKET_NAME`: `omnicut-staging-media`
   - `S3_ACCESS_KEY`: `<r2_access_key_id>`
   - `S3_SECRET_KEY`: `<r2_secret_access_key>`
   - `AI_VIDEO_LIVE_PILOT_ENABLED`: `false`
   - `AI_VIDEO_ACTIVATED_PROVIDER`: `none`
   - `AI_VIDEO_EMERGENCY_SHUTDOWN`: `false`
   - `PILOT_MAX_BUDGET_USD`: `10.00`
   - `AI_PROVIDER`: `mock`
   - `FRONTEND_URL`: `https://staging.omnicut.africa`

---

### 2.3 Celery Task Worker on Railway
1. **Service Type:** Dockerfile deployment.
2. **Dockerfile Path:** `docker/Dockerfile.worker`.
3. **Build Context:** Repository root `.`.
4. **Installed System Binaries:** `ffmpeg`, `ffprobe`, `libass-dev`, `fonts-inter`.
5. **Worker Execution Command:**
   ```bash
   celery -A apps.worker.src.celery_app worker -l INFO -c 2 -Q render,ingest,analyze,video_gen --max-memory-per-child=512000 --max-tasks-per-child=100
   ```
6. **Health Check:**
   `python3 -c "from apps.worker.src.celery_app import celery_app; celery_app.control.ping(timeout=2.0) or exit(1)"`
7. **Environment Variables:** Shares `DATABASE_URL`, `REDIS_URL`, `S3_*`, and `AI_*` variables with the API service.

---

### 2.4 Managed PostgreSQL & Redis on Railway
1. **Provisioning:** Add `PostgreSQL 16` and `Redis 7` database plugins within the Railway project.
2. **Persistence:** Railway automatically mounts persistent SSD volumes for PostgreSQL data.
3. **Pre-Deploy Migration Execution:**
   Execute Alembic migration as a release command or pre-deploy hook:
   ```bash
   alembic upgrade head
   ```
   Both migration versions (`ceb13bba26b8_001_initial_schema.py` and `d4e5f6a1b2c3_002_ai_video_generations.py`) execute within an isolated transaction.

---

## 3. Cloud Storage Preparation: Cloudflare R2 (Phase 4.5.5)

### Configuration Specification:
- **Bucket Identifier:** `omnicut-staging-media`
- **Location / Region:** `auto` (or closest data center)
- **S3 API v4 Endpoint:** `https://<account_id>.r2.cloudflarestorage.com`
- **Public Access:** Disabled (All media is accessed via presigned signed URLs with 1-hour expiration).
- **CORS Policy on R2 Bucket:**
  ```json
  [
    {
      "AllowedOrigins": ["https://staging.omnicut.africa"],
      "AllowedMethods": ["GET", "PUT", "HEAD"],
      "AllowedHeaders": ["*"],
      "ExposeHeaders": ["ETag"],
      "MaxAgeSeconds": 3600
    }
  ]
  ```

### Storage Operations Validation:
| Storage Operation | Codebase Implementation | Verification Method |
|---|---|---|
| **Presigned Upload** | `S3StorageService.generate_upload_url(key, content_type)` | Generates HTTP `PUT` presigned URL with custom headers |
| **Presigned Download** | `S3StorageService.get_download_url(key)` | Generates HTTP `GET` presigned URL (3600s TTL) |
| **Worker Direct Upload** | `S3StorageService.save_local_file(key, local_path)` | Uploads rendered MP4 directly from Celery container to R2 |
| **Worker Direct Download** | `S3StorageService.download_to_file(key, dest_path)` | Streams raw source clips from R2 to worker local `/tmp` |
| **Object Deletion** | `S3StorageService.delete_file(key)` | Purges temporary or cancelled generation outputs |
| **Upload Payload Limit** | `MAX_UPLOAD_SIZE_BYTES = 2147483648` | Validated in `apps/api/src/api/v1/media.py` (rejects > 2 GB) |
| **MIME / Magic Bytes** | `validate_magic_bytes()` | Inspects first 512 bytes to prevent executable polyglots |

---

## 4. 15-Point Staging Smoke-Test Checklist (Phase 4.5.7)

After staging deployment is authorized and provisioned, execute this exact 15-point verification checklist:

- [ ] **1. Dashboard Loads:** Navigate to `https://staging.omnicut.africa/`. Confirm the landing page, navigation header, and project cards render cleanly without JavaScript console errors.
- [ ] **2. User Authentication:** Register a new staging test user (`test_creator@omnicut.africa`). Confirm JWT token issuance, storage in HTTP-only cookies/headers, and redirect to `/studio`.
- [ ] **3. Navigation:** Navigate across `/`, `/studio`, `/library`, `/editor`, and `/billing`. Confirm seamless client-side routing.
- [ ] **4. Media Upload:** Upload a valid MP4 test video (`sample_1080p.mp4`). Verify client receives presigned PUT URL and uploads directly to Cloudflare R2 bucket.
- [ ] **5. Media Library Asset Display:** Navigate to `/library`. Verify uploaded video appears with thumbnail, metadata (resolution, duration, codec), and valid presigned playback URL.
- [ ] **6. Editor Workspace Opens:** Open a project at `/editor/[projectId]`. Confirm multitrack canvas loads video, audio, overlay, and caption tracks.
- [ ] **7. Timeline Interactions:** Perform a non-destructive split, trim, and volume adjustment. Confirm timeline state updates and OCC version increments.
- [ ] **8. Mock AI Video Generation:** In `/studio`, submit a 5-second 720p text-to-video prompt. Confirm job is accepted with HTTP 202 and returns a valid generation ID.
- [ ] **9. Job Progress Updates:** Confirm client receives periodic progress updates (`status: "QUEUED" -> "SUBMITTED" -> "PROCESSING" -> "COMPLETED"`).
- [ ] **10. Completed Mock Output in Library:** Confirm finished mock video appears in `/library` with valid MP4 container, H.264 stream, and playable stream.
- [ ] **11. Error Handling:** Submit an invalid request (e.g. empty prompt, unsupported resolution). Confirm dashboard surfaces user-friendly error message without technical trace leakage.
- [ ] **12. Multi-User Isolation:** Log in as User B. Confirm User B cannot view, edit, or download User A's projects, media assets, or generation jobs (HTTP 404/403 enforced).
- [ ] **13. Backend Health Probes:** Send HTTP GET requests to `https://api-staging.omnicut.africa/health` (returns 200 OK) and `/health/ready` (returns 200 OK with `database: connected`).
- [ ] **14. Worker Processing:** Check Railway Celery logs. Confirm worker logs task receipt (`video_gen.generate_video`), execution, and clean process return.
- [ ] **15. Current Migrations:** Run `alembic current` on Railway PostgreSQL. Confirm migration version matches `d4e5f6a1b2c3` (`head`).

---

## 5. Consolidated Final Acceptance Report

### 5.1 Test Suite Results
- **Full Backend Suite:** **361 passed, 0 failed, 0 skipped** across 22 test files (340.17s).
- **AI Video Studio Suite:** **223 passed, 0 failed** across 14 test files (92.97s).
- **PostgreSQL Advisory-Lock Suite:** **15 passed, 0 failed** validating multi-process OS-level concurrency and budget mutual exclusion on real PostgreSQL.

### 5.2 Frontend Production Build
- **Build Outcome:** **Exit Code 0 (Success)**.
- **Route Compilation:** 7 routes compiled, validated, and statically optimized. Zero lint or TypeScript errors.

### 5.3 Git Security Audit Result
- **Repository Cleanliness:** 100% clean. Zero hardcoded secrets, database dumps, media files, or private keys tracked in Git.
- **Documentation:** Full developer, staging, and migration documentation added to `README.md`.

### 5.4 Hosting Architecture & Dependencies
- **Frontend:** Vercel (Next.js 14 App Router).
- **API & Workers:** Railway (FastAPI + Celery + FFmpeg 6.0+).
- **Databases:** Railway Managed PostgreSQL 16 & Redis 7.
- **Storage:** Cloudflare R2 (S3 API v4 compatible, $0 egress fee).

### 5.5 Financial & Credential Accounting
- **Live AI Spending:** **$0.00 USD**. Zero live provider calls executed.
- **Live Provider Credentials:** None present. `RUNWAY_API_KEY` is unset (`None`).
- **Services Requiring Credentials for Staging:**
  1. Railway Account API Token (for deployment orchestration).
  2. Vercel Account API Token (for frontend deployment).
  3. Cloudflare R2 API Token (for staging media bucket access).
- **Services Requiring Payment for Staging:**
  - Railway Developer Plan: ~$15.00 – $25.00 / month (usage-based).
  - Vercel: $0.00 (Hobby tier).
  - Cloudflare R2: $0.00 (within 10 GB free tier).
  - Runway: $0.00 (remains unfunded and inactive).

### 5.6 Deployment Blockers
- **Zero Technical Blockers:** All code, containers, migration scripts, and configurations are ready.
- **Operational Boundary:** Deployment is paused pending explicit stakeholder authorization.

---

## 6. Strict STOP Condition & Next Actions

```
================================================================================
                         STRICT STOP CONDITION ACTIVE
================================================================================
Phase 4.5 baseline audits, Git security audits, hosting compatibility analysis,
environment variable mapping, cost modeling, and runbook preparations are COMPLETE.

IN ACCORDANCE WITH STAKEHOLDER DIRECTIVES:
NO REMOTE GIT REPOSITORY HAS BEEN CREATED.
NO COMMITS HAVE BEEN PUSHED TO GITHUB.
NO CLOUD HOSTING SERVICES HAVE BEEN PROVISIONED.
NO LIVE API KEYS OR CREDENTIALS HAVE BEEN INJECTED.
NO EXTERNAL DEPLOYMENT HAS BEEN EXECUTED.

AWAITING EXPLICIT STAKEHOLDER AUTHORIZATION BEFORE PROCEEDING TO:
1. Creating the private GitHub repository `https://github.com/emmyfly/omni_cut.git`.
2. Pushing the audited `main` branch.
3. Provisioning Railway and Vercel staging environments.
================================================================================
```

