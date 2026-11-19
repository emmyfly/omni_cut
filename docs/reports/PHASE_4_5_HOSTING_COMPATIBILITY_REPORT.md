# OmniCut AI Video Studio — Phase 4.5 Hosting Compatibility Report
**Report Identifier:** `PHASE_4_5_HOSTING_COMPATIBILITY_REPORT.md`  
**Phase:** 4.5.2 — Hosting Compatibility Audit  
**Date:** November 3, 2026  
**Status:** COMPLETE & VERIFIED  
**Classification:** Cloud Architecture Evaluation & Deployment Specifications

---

## 1. Executive Summary

This report delivers a rigorous technical evaluation of the proposed deployment architecture for **OmniCut AI Video Studio**:
- **Web Frontend:** Vercel (Next.js 14 App Router)
- **REST API Backend:** Railway (FastAPI / Uvicorn container)
- **Background Worker:** Railway (Celery + FFmpeg container)
- **Managed Relational Database:** Railway Managed PostgreSQL 16
- **Managed Cache & Broker:** Railway Managed Redis 7
- **Object & Media Storage:** Cloudflare R2 (S3 API v4 compatible)
- **Source Control:** Private GitHub Repository

### Compatibility Verdict: FULLY COMPATIBLE (Zero Architecture Blockers)
All critical infrastructure contracts—including dynamic PostgreSQL URL normalization, client-side direct S3/R2 presigned uploading, Celery FFmpeg rendering, Next.js reverse-proxy rewriting, and stateless JWT authentication—have been audited, implemented, and verified against real code and test suites.

---

## 2. Component-by-Component Hosting Evaluation

### 2.1 Web Frontend: Vercel
- **Framework:** Next.js 14.2.5 (App Router).
- **Build Command:** `next build` (configured in `apps/web/package.json`).
- **Root Directory Setting:** `apps/web`.
- **Node.js Runtime:** Node.js 20.x LTS.
- **Reverse Proxy Architecture:**
  In `apps/web/next.config.mjs`, all `/api/:path*` requests are automatically rewritten to the backend API endpoint (`INTERNAL_API_URL` or `NEXT_PUBLIC_API_URL`):
  ```javascript
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${rewriteTarget}/api/:path*`,
      },
    ];
  }
  ```
  **Benefits for Staging:**
  1. **Zero Browser CORS Complexity:** The browser issues requests to the same origin (`https://staging.omnicut.africa/api/...`), completely avoiding cross-origin preflight (`OPTIONS`) latency or header rejections.
  2. **Security:** Direct backend endpoints do not need to be hardcoded into frontend client-side JavaScript bundles.
- **Static vs Dynamic Routes:**
  - 6 routes are prerendered as high-performance static HTML/JS (`/`, `/studio`, `/library`, `/billing`, `/_not-found`).
  - 1 route is dynamically server-rendered (`/editor/[projectId]`).
- **Verdict:** **100% Compatible with Vercel Hobby & Pro tiers.**

---

### 2.2 REST API Backend: Railway
- **Framework:** FastAPI 0.115 / Starlette / Uvicorn.
- **Container Strategy:** Multi-stage Dockerfile (`docker/Dockerfile.api`) based on `python:3.12-slim-bookworm`.
- **Startup Command:**
  ```bash
  uvicorn apps.api.src.main:app --host 0.0.0.0 --port $PORT --workers 2 --timeout-keep-alive 65
  ```
  Railway dynamically injects the `$PORT` environment variable; Uvicorn binds to `0.0.0.0:$PORT`.
- **Liveness & Readiness Probes:**
  - **Liveness Probe:** `GET /health` — shallow HTTP 200 ping confirming event loop responsiveness.
  - **Readiness Probe:** `GET /health/ready` — deep database probe performing `SELECT 1` through SQLAlchemy async session pool. Returns 503 Service Unavailable if database connection is down.
- **Statelessness:**
  - Authentication uses HS256-signed JWTs (`User` ID, email, role).
  - Rate limiting uses Redis token buckets (or memory fallback in single-instance mode).
  - Zero local state is written to container disk. Fully horizontally scalable across multiple Railway instances.
- **Verdict:** **100% Compatible with Railway.**

---

### 2.3 Background Task Worker: Railway
- **Engine:** Celery 5.4.0 with Redis broker.
- **Container Strategy:** Dedicated Dockerfile (`docker/Dockerfile.worker`) based on `debian:bookworm-slim`.
- **Media Transcoding Dependencies:**
  - `ffmpeg` (version 6.0+)
  - `libass-dev` (styled subtitle rendering)
  - `fonts-inter` (clean, cross-platform typography)
  - Installed system-wide via `apt-get install -y ffmpeg libass-dev fonts-inter`.
- **Startup Command:**
  ```bash
  celery -A apps.worker.src.celery_app worker -l INFO -c 2 -Q render,ingest,analyze,video_gen --max-memory-per-child=512000 --max-tasks-per-child=100
  ```
- **Process Isolation & Memory Safety:**
  - Container runs as unprivileged user `omnicut` (UID 10001).
  - `--max-memory-per-child=512000` (500 MB) prevents long-term FFmpeg memory leaks.
  - `--max-tasks-per-child=100` recycles worker processes periodically.
- **Health Check:**
  - Railway worker healthcheck command: `python3 -c "from apps.worker.src.celery_app import celery_app; celery_app.control.ping(timeout=2.0) or exit(1)"`.
- **Verdict:** **100% Compatible with Railway.**

---

### 2.4 Managed Database: Railway PostgreSQL 16
- **Engine:** PostgreSQL 16.
- **Connection URL Normalization:**
  Railway provides `DATABASE_URL` formatted as `postgresql://...` or `postgres://...`.
  SQLAlchemy's `create_async_engine` requires the `postgresql+asyncpg://` dialect.
  OmniCut automatically normalizes connection strings in `apps/api/src/db/session.py` and `migrations/env.py`:
  ```python
  if url.startswith("postgres://"):
      url = url.replace("postgres://", "postgresql+asyncpg://", 1)
  elif url.startswith("postgresql://"):
      url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
  ```
- **Connection Pool Tuning:**
  - `DB_POOL_SIZE = 10`
  - `DB_MAX_OVERFLOW = 20`
  - `DB_POOL_TIMEOUT = 30`
  - `DB_POOL_RECYCLE = 1800` (recycles connections before Railway proxy timeouts)
  - `DB_POOL_PRE_PING = True` (detects dropped TCP connections before issuing queries)
- **PostgreSQL Advisory Locks:**
  OmniCut uses native PostgreSQL advisory locks (`pg_try_advisory_xact_lock(847291047)`) for financial budget reservation concurrency. Fully supported on Railway PostgreSQL.
- **Schema Migrations:**
  Alembic runs via Railway pre-deploy release command:
  ```bash
  alembic upgrade head
  ```
- **Verdict:** **100% Compatible with Railway Managed PostgreSQL.**

---

### 2.5 Managed Broker: Railway Redis 7
- **Engine:** Redis 7.0.
- **Connection Configuration:**
  - Injected via `REDIS_URL=redis://default:<password>@<host>:<port>`.
  - Supports Celery broker (`celery_app.py`) and result backend.
  - Connection pooling configured with `socket_timeout=5.0` and `retry_on_timeout=True`.
- **Verdict:** **100% Compatible with Railway Managed Redis.**

---

### 2.6 Media Storage: Cloudflare R2
- **Protocol:** S3 API v4 compatible.
- **Configuration Parameters:**
  - `S3_ENDPOINT_URL`: `https://<cloudflare_account_id>.r2.cloudflarestorage.com`
  - `S3_REGION`: `auto`
  - `S3_BUCKET_NAME`: `omnicut-staging-media`
  - `S3_ACCESS_KEY`: `<r2_access_key_id>`
  - `S3_SECRET_KEY`: `<r2_secret_access_key>`
  - `USE_LOCAL_STORAGE_FALLBACK`: `false`
- **Implementation Audit (`apps/api/src/services/storage_service.py`):**
  - Uses `boto3.client("s3", endpoint_url=..., config=Config(signature_version="s3v4", s3={"addressing_style": "path"}))`.
  - Generates presigned PUT URLs for direct browser uploading (`generate_upload_url`). Large video files never saturate API container bandwidth.
  - Generates presigned GET URLs with configurable expiration (`get_download_url`).
  - Worker streams directly from and to R2 via `save_local_file` and `download_to_file`.
- **Zero Egress Fees:** Cloudflare R2 charges $0 for data egress, making it dramatically cheaper than AWS S3 for video streaming.
- **Verdict:** **100% Compatible with Cloudflare R2.**

---

## 3. Potential Architectural Risks & Mitigations

| Risk Vector | Description | Severity | Mitigation Implemented |
|---|---|:---:|---|
| **Ephemeral Filesystem** | Railway containers destroy local disk on restart. Stored uploads would be lost if saved locally. | **Critical** | `S3StorageService` uploads all final videos to Cloudflare R2. Local disk is used strictly for temporary scratch rendering (`/tmp/omnicut_*`). |
| **Worker OOM Crashes** | High-resolution FFmpeg transcoding spikes memory. | **High** | Worker Celery options `--max-memory-per-child=512000` enforce process recycling. Container memory ceiling set to 1.5 GB on Railway. |
| **Upload Timeout & Bandwidth** | 2 GB video uploads through API container would exhaust Railway request timeouts. | **High** | Direct S3/R2 presigned upload URLs (`generate_upload_url`). Browser uploads directly to Cloudflare R2. |
| **PostgreSQL Pool Exhaustion** | Multiple Uvicorn and Celery workers opening connections concurrently. | **Medium** | SQLAlchemy connection pooling tuned (`pool_size=10`, `max_overflow=20`, `pool_pre_ping=True`). |
| **Client CORS Errors** | Cross-origin requests between Vercel and Railway rejected by browser. | **Low** | Vercel Next.js `next.config.mjs` reverse-proxies `/api/:path*` server-side, eliminating CORS entirely. |

---

## 4. Conclusion

The proposed architecture (Vercel + Railway + Cloudflare R2) is completely compatible with OmniCut AI Video Studio's codebase without requiring any foundational architectural rewrites. All required connection normalizations, health probes, Dockerfiles, and storage adapters are already present and verified in the repository.

