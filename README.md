# OmniCut AI Video Editor

[![Python](https://img.shields.io/badge/Python-3.12-3776AB.svg?style=flat&logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688.svg?style=flat&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Next.js](https://img.shields.io/badge/Next.js-14.2-black.svg?style=flat&logo=next.js&logoColor=white)](https://nextjs.org)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.0-3178C6.svg?style=flat&logo=typescript&logoColor=white)](https://typescriptlang.org)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1.svg?style=flat&logo=postgresql&logoColor=white)](https://postgresql.org)
[![Redis](https://img.shields.io/badge/Redis-7.0-DC382D.svg?style=flat&logo=redis&logoColor=white)](https://redis.io)
[![FFmpeg](https://img.shields.io/badge/FFmpeg-6.0-007808.svg?style=flat&logo=ffmpeg&logoColor=white)](https://ffmpeg.org)
[![License](https://img.shields.io/badge/License-Proprietary-red.svg?style=flat)](LICENSE)

OmniCut is an enterprise-grade, AI-powered non-destructive video editing platform designed for digital content creators, media studios, and modern production teams. Built with a cloud-native microservices architecture, OmniCut combines an interactive web-based editing timeline with hardware-accelerated FFmpeg rendering, multimodal LLM copilots (Google Gemini and OpenAI GPT-4o), and tailored localization workflows for emerging creator economies across Africa and beyond.

---

## 🌟 Key Capabilities

### 1. Non-Destructive Multitrack Editing Workspace
- **Timeline Engine:** Full multitrack sequencing supporting video, audio, overlay, and caption tracks.
- **Precision Trimming & Transitions:** Non-destructive trim, slip, ripple edit, split, and cross transitions (Cross Dissolve, Fade to Black, Dip to Color, Slide, Wipe, Blur Dissolve).
- **Safe Area & Aspect Presets:** Native support for 16:9 (YouTube), 9:16 (TikTok / Reels / Shorts), 1:1 (Square), and 4:5 (Social Feed).

### 2. Multimodal AI Video Intelligence
- **AI Video Copilot:** Natural-language editing instructions (Gemini / GPT-4o providers) compiled into validated, non-destructive timeline edits: trims, aspect-ratio changes, transitions, audio mute/enhance. Silence removal is available as its own tool, not inside AI plans yet.
- **Content Analysis:** Scene-change detection with keyframes and silence detection (FFmpeg-based) with editing recommendations.
- **Captions:** Caption tracks with styling, SRT/VTT import and export, and burned-in rendering. You can create evenly timed captions from your own script.
- **Subtitle Interoperability:** Full bidirectional SRT and WebVTT import/export with styled burned-in caption rendering.

> **Not implemented yet:** speech-to-text (transcription), speaker diarization, and translation into Yorùbá, Hausa, Igbo, Nigerian Pidgin or Swahili. The code paths exist as placeholders; they return "not available yet" by default and only produce sample output when `ALLOW_PLACEHOLDER_AI=true` (development only, refused in production). See `docs/reports/` for history.

### 3. Emerging Market & African Localization
- **Culturally Attuned Templates:** Pre-designed, parameterizable presets for Afrobeats visualizers, Nollywood cinematic trailers, tech explainers, comedy skits, and social commerce promos.
- **Bandwidth-Optimized Media Pipeline:** Resumable chunked uploading, automated low-bitrate proxy generation, and deferred cloud rendering.
- **Regional Payment Integrations:** Paystack and Flutterwave gateway integrations supporting NGN, KES, ZAR, and USD.

### 4. High-Performance Distributed Rendering
- **FFmpeg Filtergraph Engine:** Complex multi-layer video synthesis, audio normalization, watermarking, and font-rendered subtitles.
- **Scalable Background Processing:** Redis-backed worker queues and Celery job distribution with automatic failure recovery, task deduplication, and progress tracking.
- **Strict Data Integrity:** Original raw footage is immutable; all edits are stored as versioned timeline specifications.

---

## 🏗️ Architecture Overview

The platform is structured as a modular monorepo:

```
├── apps/
│   ├── api/                   # Python FastAPI REST API
│   │   ├── src/
│   │   │   ├── core/          # Security, auth, config, database, rate limiting
│   │   │   ├── models/        # SQLAlchemy ORM models
│   │   │   ├── routers/       # REST endpoints (auth, projects, media, render, ai, templates)
│   │   │   └── services/      # Ingestion, S3 storage, AI client, payments
│   │   └── tests/             # Pytest test suite (100+ unit, integration, and security tests)
│   ├── worker/                # Celery & async background render workers
│   │   ├── src/
│   │   │   └── render_engine/ # FFmpeg execution pipeline & filtergraphs
│   │   └── tests/             # Worker regression and recovery test suites
│   ├── web/                   # Next.js 14 frontend web application
│   │   └── src/
│   │       ├── app/           # App router pages (workspace, templates, auth)
│   │       ├── components/    # Timeline canvas, monitor player, caption editor
│   │       └── lib/           # API client, types, and state stores
│   └── storage_data/          # Local storage fallback directory (ignored by git)
├── packages/
│   └── timeline_spec/         # Shared Timeline JSON schema & validation models
├── docker/                    # Production Dockerfiles and docker-compose configurations
│   ├── Dockerfile.api         # Hardened non-root FastAPI multi-stage container
│   └── docker-compose.prod.yml# Production stack (API, Worker, Postgres, Redis, MinIO)
└── scripts/                   # Production operations & disaster recovery tools
    ├── backup_manager.py      # Automated PostgreSQL & S3 backup/restore orchestrator
    ├── deploy_check.sh        # Pre-flight production environment verification script
    └── dev-services.sh        # Local development helper
```

---

## 🚀 Quickstart & Local Development

### Prerequisites
- **Python:** 3.12+
- **Node.js:** 18.17+ / 20+
- **FFmpeg:** 6.0+ (`sudo apt install ffmpeg` on Ubuntu/Debian)
- **Redis:** 7.0+ (`sudo apt install redis-server`)
- **PostgreSQL:** 16+ (Optional for dev; SQLite is used as offline fallback)

---

### Step 1: Clone & Configure Environment

```bash
# Copy the environment template
cp .env.example .env

# Review and edit your local configuration
nano .env
```

### Step 2: Backend Setup (FastAPI & Workers)

```bash
# Create and activate Python virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install backend dependencies
pip install --upgrade pip
pip install -r apps/api/requirements.txt
pip install -r apps/worker/requirements.txt
pip install -e packages/timeline_spec

# Run backend test suite to verify installation
pytest
```

Start the FastAPI development server:
```bash
uvicorn apps.api.src.main:app --host 0.0.0.0 --port 8000 --reload
```
Interactive API documentation will be available at: `http://localhost:8000/docs`.

---

### Step 3: Frontend Setup (Next.js)

In a new terminal window:
```bash
cd apps/web

# Install frontend dependencies
npm install

# Start the Next.js development server
npm run dev
```
The web application will be live at: `http://localhost:3000`.

---

## 🧪 Staging Environment Setup

OmniCut provides a fully isolated staging topology for local and CI/CD verification before any cloud deployment:

### 1. Launch Staging Containers
The staging topology runs PostgreSQL 16 and Redis 7 bound strictly to `127.0.0.1` loopback to prevent external exposure:
```bash
docker compose -f docker/docker-compose.staging.yml up -d
```
- **PostgreSQL 16 Staging:** `127.0.0.1:5439` (database: `omnicut_staging`)
- **Redis 7 Staging:** `127.0.0.1:6389`

### 2. Configure Staging Environment
```bash
cp config/environments/staging.env.example .env.staging
```
All staging configuration files use safe, non-production placeholder values. No private credentials or live API keys are required to clone and run the staging environment.

### 3. Run Database Migrations
OmniCut uses Alembic for declarative schema migrations. Apply migrations to the staging database:
```bash
alembic upgrade head
```
All migrations (`migrations/versions/`) are tracked in source control and are safe to run against blank databases.

### 4. Cloudflare R2 Storage (S3-Compatible)
In staging, media storage uses Cloudflare R2 or MinIO via the standard S3 API v4:
```ini
S3_ENDPOINT_URL=https://<account_id>.r2.cloudflarestorage.com
S3_REGION=auto
S3_BUCKET_NAME=omnicut-staging-media
S3_ACCESS_KEY=replace_with_r2_access_key
S3_SECRET_KEY=replace_with_r2_secret_key
USE_LOCAL_STORAGE_FALLBACK=false
```
When credentials are not configured, OmniCut automatically falls back to secure local disk storage (`USE_LOCAL_STORAGE_FALLBACK=true`).

---

## 🛡️ AI Video Studio Safety Guards & Fail-Closed Invariants

OmniCut AI Video Studio includes strict financial, security, and concurrency safeguards:
- **Default Isolation:** Mock generation is active by default; live provider API calls require explicit multi-layer activation.
- **Fail-Closed Flags:**
  ```ini
  AI_VIDEO_LIVE_PILOT_ENABLED=false
  AI_VIDEO_ACTIVATED_PROVIDER=none
  AI_VIDEO_EMERGENCY_SHUTDOWN=false
  RUNWAY_API_KEY=None
  PILOT_MAX_BUDGET_USD=10.00
  ```
- **Advisory-Lock Budget Guard:** PostgreSQL advisory locks (`id: 847291047`) guarantee zero over-budget spend under concurrent request bursts.
- **Circuit Breakers:** Ambiguous submission timeouts immediately halt further upstream submissions until administrative reconciliation.


---

## ⚙️ Environment Variables

The application is configured using environment variables defined in `.env` (derived from `.env.example`). Key configurations include:

| Variable | Description | Default / Example | Required in Prod |
|---|---|---|:---:|
| `ENVIRONMENT` | Deployment stage (`development`, `test`, `production`) | `development` | Yes |
| `SECRET_KEY` | Cryptographic key for HS256 JWT tokens (min 32 chars) | Random 64-hex string | **Yes** |
| `REQUIRE_AUTH` | Enforces mandatory JWT Bearer authentication | `true` | **Yes** |
| `DATABASE_URL` | Async PostgreSQL connection string | `postgresql+asyncpg://...` | **Yes** |
| `REDIS_URL` | Redis instance for job queues and rate limiting | `redis://localhost:6379/0` | **Yes** |
| `ENABLE_CELERY` | Offload rendering tasks to Celery workers | `true` | Recommended |
| `USE_LOCAL_STORAGE_FALLBACK` | Use local disk instead of S3 | `false` | Prod: `false` |
| `S3_ENDPOINT_URL` | S3-compatible API endpoint | `https://s3.amazonaws.com` | If S3 enabled |
| `S3_ACCESS_KEY` | Storage access key | `AKIA...` | If S3 enabled |
| `S3_SECRET_KEY` | Storage secret key | `...` | If S3 enabled |
| `S3_BUCKET_NAME` | Media asset bucket name | `omnicut-production-media` | If S3 enabled |
| `MAX_UPLOAD_SIZE_BYTES` | Maximum single media upload ceiling | `2147483648` (2 GB) | Yes |
| `AI_PROVIDER` | Video intelligence engine (`gemini`, `openai`, `mock`) | `gemini` | Optional |
| `GEMINI_API_KEY` | Google AI Studio / Vertex AI API key | `AIzaSy...` | If using Gemini |
| `OPENAI_API_KEY` | OpenAI API key | `sk-...` | If using OpenAI |
| `PAYSTACK_SECRET_KEY` | Paystack live/test secret key | `sk_live_...` | For payments |
| `FLUTTERWAVE_SECRET_KEY` | Flutterwave live/test secret key | `FLWSECK-...` | For payments |
| `PAYMENT_WEBHOOK_SECRET` | Secret key for verifying gateway webhook HMAC | Random 32-hex string | **Yes** |
| `FRONTEND_URL` | Allowed client origin for CORS and callbacks | `https://app.omnicut.africa` | **Yes** |
| `NEXT_PUBLIC_API_URL` | Frontend REST API base endpoint | `http://localhost:8000/api/v1` | **Yes** |

---

## 🔒 Security & Hardening Controls

OmniCut enforces zero-trust security controls across all application tiers:
- **Authentication & RBAC:** HS256-signed JWTs with expiration checks and role validation (`admin`, `creator_pro`, `free`).
- **Input & Upload Sanitation:** Strict MIME validation and binary magic-byte inspection (disallowing polyglots and executable headers).
- **Path Traversal Defenses:** Safe path resolution preventing directory escape on all storage reads and writes.
- **HMAC Signature Verification:** Webhook callbacks from Paystack and Flutterwave are validated via timing-safe cryptographic SHA-512 comparison.
- **Rate Limiting:** IP and user-based token-bucket rate limiting across API endpoints to prevent denial-of-service.
- **Container Isolation:** Docker containers execute as unprivileged system users (`omnicut` UID 10001).

---

## 🚢 Production Deployment & Pre-Flight

### Automated Deployment Verification
Before deploying to production, execute the pre-flight check script:
```bash
bash scripts/deploy_check.sh
```
This script audits:
1. Production environment variable enforcement (rejects weak/default secrets).
2. PostgreSQL database connectivity and asyncpg driver.
3. Redis worker queue connectivity.
4. S3 / MinIO storage availability.
5. System FFmpeg binary and libx264/aac codec installation.
6. Execution of the complete backend regression test suite.

### Disaster Recovery & Backups
OmniCut includes an enterprise backup manager for zero-data-loss operational safety:
```bash
# Create a verified database and metadata snapshot
python3 scripts/backup_manager.py backup

# List existing verified backups
python3 scripts/backup_manager.py list

# Restore database from snapshot
python3 scripts/backup_manager.py restore --file /path/to/backup.sql.gz
```

---

## 🧪 Testing

The repository maintains full regression test suites covering API endpoints, timeline manipulation, FFmpeg rendering, and failure recovery:

```bash
# Run backend tests
source .venv/bin/activate
pytest -v

# Run frontend production build & type checks
npm --prefix apps/web run build
```

---

## 📚 Documentation
- [`docs/`](docs/) — deployment architecture, configuration, infrastructure planning and the release candidate notes.
- [`docs/database_migrations.md`](docs/database_migrations.md) — how schema changes are made and applied, and how the live database is checked for drift.
- [`docs/reports/`](docs/reports/) — dated phase audits and verification reports (AI video studio phases 3–4, deployment readiness for phase 4.5). Historical records, not required reading for development.

---

## 📄 License
Proprietary. All rights reserved © 2026 OmniCut Technologies.

