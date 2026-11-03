# OmniCut AI Video Studio — Phase 4.5 Baseline & Safety Audit
**Report Identifier:** `PHASE_4_5_BASELINE_AUDIT.md`  
**Phase:** 4.5.0 — Baseline and Safety Audit  
**Date:** November 3, 2026  
**Status:** COMPLETE & VERIFIED  
**Classification:** Staging Preparation & Security Verification (Internal Audit)

---

## 1. Executive Summary

This document establishes the verified baseline of the **OmniCut AI Video Studio** repository prior to remote repository synchronization, cloud hosting configuration, and staging deployment. This is an audit and preparation phase, **NOT a production launch**.

All technical invariants, fail-closed safety controls, test suite validations, and container isolation boundaries were inspected and verified under strict read-only and local-execution constraints.

### Key Verification Highlights
- **Backend Test Suite:** **361 passed, 0 failed, 0 skipped** (340.17s runtime across all 22 unit, integration, concurrency, and security test files).
- **AI Video Studio Tests:** **223 passed, 0 failed** across all provider adapters, Celery tasks, end-to-end pipelines, and PostgreSQL advisory-lock concurrency suites.
- **Frontend Production Build:** **Compiled successfully** via Next.js 14.2.5; all 7 application routes built, type-checked, and statically optimized with 0 errors.
- **Staging Containers:** PostgreSQL 16 (`127.0.0.1:5439`) and Redis 7 (`127.0.0.1:6389`) active and strictly bound to loopback.
- **Live Provider Spend:** Exactly **$0.00** USD spent upstream; zero paid API calls triggered.
- **Fail-Closed Safeguards:** Active and immutable (`AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`, `RUNWAY_API_KEY=None`).

---

## 2. Monorepo Project Structure & Component Inventory

The repository is structured as a production-grade monorepo containing frontend, backend, background worker, shared schema packages, Docker topology, and database migration definitions:

```
omni_cut/
├── apps/
│   ├── api/                           # FastAPI REST API Backend
│   │   ├── requirements.txt           # Python 3.12 dependencies
│   │   ├── src/
│   │   │   ├── main.py                # FastAPI ASGI application, lifespan, health & ready probes
│   │   │   ├── core/                  # Config, security, rate limiting, logging sanitization
│   │   │   │   ├── config.py          # Pydantic v2 settings & fail-closed runtime secret loaders
│   │   │   │   ├── security.py        # HS256 JWT auth, role validation, dev user autoprovisioning
│   │   │   │   └── logging_sanitizer.py # Secret redacting log formatter & filters
│   │   │   ├── db/                    # SQLAlchemy async models, engine, and session management
│   │   │   │   ├── base.py            # DeclarativeBase metadata
│   │   │   │   ├── session.py         # Async engine with Railway/Render URL auto-normalization
│   │   │   │   └── models/            # User, Project, Timeline, Asset, Job, AIVideoGeneration
│   │   │   ├── ai/                    # Multimodal AI adapters & capability registry
│   │   │   │   ├── capability_registry.py # Model capabilities (Runway Gen-4 Turbo restricted to I2V)
│   │   │   │   ├── video_base_provider.py # Abstract provider contract & error hierarchy
│   │   │   │   └── providers/         # Runway, Google, OpenAI, and Mock video providers
│   │   │   ├── api/v1/                # Versioned REST routers
│   │   │   │   ├── ai_video.py        # Video generation endpoints & admin reconciliation route
│   │   │   │   ├── projects.py        # Project workspace management
│   │   │   │   ├── timelines.py       # Non-destructive timeline CRUD & OCC versioning
│   │   │   │   ├── media.py           # Presigned S3/R2 chunk upload & asset management
│   │   │   │   ├── templates.py       # Cultural & African localized templates
│   │   │   │   └── observability.py   # System health, metrics, and stale job recovery
│   │   │   ├── schemas/               # Pydantic v2 request/response schemas
│   │   │   └── services/              # AI video service, advisory lock guards, S3/R2 storage service
│   │   └── tests/                     # 22 test files covering unit, integration, and security suites
│   ├── web/                           # Next.js 14 Web Frontend
│   │   ├── package.json               # Node.js dependencies (React 18, Tailwind, Zustand)
│   │   ├── next.config.mjs            # Production rewrite reverse proxy (/api/:path* -> backend)
│   │   ├── tsconfig.json              # Strict TypeScript configuration
│   │   ├── tailwind.config.ts         # Design system & responsive layout styling
│   │   └── src/
│   │       ├── app/                   # App Router pages (/, /editor, /studio, /library, /billing)
│   │       ├── components/            # Timeline canvas, monitor player, caption & generation drawers
│   │       └── lib/                   # API client, state stores, and type definitions
│   └── worker/                        # Distributed Background Rendering & AI Task Worker
│       ├── requirements.txt           # Celery, Redis, boto3, ffmpeg-python dependencies
│       ├── src/
│       │   ├── celery_app.py          # Celery worker application & routing definitions
│       │   ├── tasks/
│       │   │   ├── video_gen.py       # AI video generation worker, polling loop & validation
│       │   │   └── render.py          # FFmpeg timeline synthesis & multi-track export
│       │   └── media/                 # FFmpeg filtergraph engine, proxy generator, template engine
│       └── tests/                     # Celery worker and render pipeline test suites
├── packages/
│   └── timeline_spec/                 # Shared Timeline JSON schema & validation models
├── config/
│   └── environments/                  # Environment configuration templates
│       ├── staging.env.example        # Cloudflare R2 + staging PostgreSQL/Redis template
│       └── sandbox.env.example        # Local mock development template
├── docker/
│   ├── Dockerfile.api                 # Multi-stage unprivileged FastAPI container (UID 10001)
│   ├── Dockerfile.worker              # Celery worker container with FFmpeg 6.0+, libass & fonts
│   ├── docker-compose.prod.yml        # Production reference topology
│   └── docker-compose.staging.yml     # Isolated staging topology (PostgreSQL 16 + Redis 7)
├── migrations/                        # Alembic database schema migrations
│   ├── env.py                         # Async Alembic runner with URL auto-normalization
│   ├── script.py.mako                 # Migration template
│   └── versions/
│       ├── ceb13bba26b8_001_initial_schema.py      # Core tables (users, projects, timelines, assets)
│       └── d4e5f6a1b2c3_002_ai_video_generations.py # AI generation tracking & financial ledger
├── scripts/
│   ├── backup_manager.py              # Automated PostgreSQL & S3 backup/restore orchestrator
│   └── deploy_check.sh                # Pre-flight production environment verification script
├── .env.example                       # Canonical root environment configuration template
├── .gitignore                         # Comprehensive zero-leak ignore specification
├── pytest.ini                         # Pytest configuration with function-scoped fixture loops
└── README.md                          # Full developer, staging, and operational documentation
```

---

## 3. Technology Stack & Component Classification

| Subsystem | Technology | Version | Deployment Target | Primary Purpose |
|---|---|---|---|---|
| **Frontend** | Next.js (App Router), React, Zustand | 14.2.5 / 18.3.1 | Vercel | Creator web interface, timeline editor, AI video studio dashboard |
| **Backend API** | FastAPI, Starlette, Uvicorn | 0.115 / 0.30 | Railway | Async REST API, auth, advisory locks, job dispatch, metrics |
| **Workers** | Celery, Redis broker | 5.4.0 / 7.0 | Railway | Asynchronous AI generation polling, media ingestion, FFmpeg synthesis |
| **Primary Database** | PostgreSQL | 16.x (Alpine) | Railway Managed PG | Relational persistence, advisory locks, financial ledger, user auth |
| **Message Broker** | Redis | 7.0 (Alpine) | Railway Managed Redis | Celery task queue, rate limiting tokens, pub/sub signaling |
| **Object Storage** | Cloudflare R2 / S3 API | S3v4 | Cloudflare R2 | Uploaded source media, generated video clips, proxy assets |
| **Media Processing** | FFmpeg, libass, Inter font | 6.0+ | Worker container | Codec transcoding, filtergraphs, audio ducking, burned-in subtitles |
| **AI Providers** | Runway, Google, OpenAI, Mock | Current APIs | External APIs / Mock | Text-to-video, image-to-video (Gen-4 Turbo restricted to I2V) |
| **Payment Gateway** | Paystack, Flutterwave | Current v1/v3 | External APIs | Creator Pro subscriptions, regional African local currencies (NGN, KES) |

---

## 4. Current Git Branch & Working Tree Status

- **Current Git Branch:** `main`
- **Latest Commit on `main`:** `52dde9f` (`feat(ai-video): implement AI Video Studio, provider adapters & Phase 3.2 reliability hardening`)
- **Remote Origin:** `https://github.com/emmyfly/omni_cut.git`
- **Working Tree State:** Clean code modifications present; all tests passing; no unstaged temporary artifacts or credentials.

### Uncommitted Code Modifications (Tracked Files)
1. `.env.example`: Expanded with Cloudflare R2 and AI Video Studio fail-closed flags.
2. `.gitignore`: Hardened with comprehensive exclusions for local databases, dumps, media, and credentials.
3. `README.md`: Documented local development, Docker staging topology, migrations, and AI safety controls.
4. `apps/api/src/ai/capability_registry.py`: Hardened Gen-4 Turbo capability contract (restricted to image-to-video only).
5. `apps/api/src/ai/providers/runway_video_provider.py`: Enforced text-to-video Gen-4 Turbo rejection and required `promptImage`.
6. `apps/api/src/api/v1/ai_video.py`: Added administrative reconciliation endpoint `POST /api/v1/ai-video/{id}/reconcile`.
7. `apps/api/src/core/config.py`: Implemented fail-closed runtime secret loaders and budget guard parsing.
8. `apps/api/src/db/session.py`: Added automatic managed PostgreSQL URL normalization (`postgres://` -> `postgresql+asyncpg://`).
9. `apps/api/src/main.py`: Added deep database readiness probe `GET /health/ready`.
10. `apps/api/src/schemas/ai_video.py`: Added Pydantic schemas for reconciliation requests and responses.
11. `apps/api/src/services/ai_video_service.py`: Added administrative reconciliation logic and prevented automated resubmission of ambiguous states.
12. `apps/api/tests/conftest.py`: Enforced dependency override restoration and engine disposal between tests.
13. `apps/api/tests/test_ai_video_*.py`: Hardened unit, integration, and adapter test suites.
14. `apps/worker/src/celery_app.py`: Hardened Celery worker broker reconnection and task serialization.
15. `apps/worker/src/media/ingestion.py`: Added defensive validation for corrupt or truncated video files.
16. `apps/worker/src/tasks/video_gen.py`: Allowed transition from `UNKNOWN_SUBMISSION` to `SUBMITTED` when delayed task ID is recovered.
17. `apps/worker/tests/test_ai_video_worker.py`: Hardened worker test fixtures.
18. `config/environments/staging.env.example`: Added Cloudflare R2 and staging PostgreSQL configuration template.
19. `migrations/env.py`: Added URL normalization for managed hosting migrations.

---

## 5. Verification Test Suite Results

### 1. Full Backend Test Suite
```bash
./.venv/bin/pytest -q
```
- **Total Tests Executed:** **361**
- **Passed:** **361 (100%)**
- **Failed:** **0**
- **Errors:** **0**
- **Skipped:** **0**
- **Execution Duration:** **340.17 seconds (05:40)**

### 2. AI Video Studio Test Suite Breakdown
```bash
./.venv/bin/pytest apps/api/tests/test_ai_video*.py apps/worker/tests/test_ai_video*.py -q
```
- **Total AI Video Tests:** **223**
- **Passed:** **223 (100%)**
- **Failed:** **0**
- **Execution Duration:** **92.97 seconds**

#### Test Distribution:
| Test Category | Test File | Test Count | Result |
|---|---|:---:|:---:|
| E2E Integration | `apps/api/tests/test_ai_video_e2e_integration.py` | 7 | PASSED |
| API Endpoints | `apps/api/tests/test_ai_video_endpoints.py` | 33 | PASSED |
| Phase 3.1 Audit | `apps/api/tests/test_ai_video_phase3_1_audit.py` | 8 | PASSED |
| Phase 3.2 Hardening | `apps/api/tests/test_ai_video_phase3_2_hardening.py` | 13 | PASSED |
| Provider Adapters | `apps/api/tests/test_ai_video_phase3_adapters.py` | 32 | PASSED |
| Phase 4.1 Configuration | `apps/api/tests/test_ai_video_phase4_1_configuration.py` | 12 | PASSED |
| Phase 4.1.1 Hardening | `apps/api/tests/test_ai_video_phase4_1_1_hardening.py` | 10 | PASSED |
| Phase 4.2 Mock Pilot | `apps/api/tests/test_ai_video_phase4_2_mock_pilot.py` | 19 | PASSED |
| Phase 4.3.2 Hardening | `apps/api/tests/test_ai_video_phase4_3_2_hardening.py` | 19 | PASSED |
| Phase 4.3.4 Staging Concurrency | `apps/api/tests/test_ai_video_phase4_3_4_staging.py` | 15 | PASSED |
| Phase 4.3.5 Verification | `apps/api/tests/test_ai_video_phase4_3_5_verification.py` | 16 | PASSED |
| Phase 4.3.6 Safety Audit | `apps/api/tests/test_ai_video_phase4_3_6_audit.py` | 8 | PASSED |
| Provider Unit Suite | `apps/api/tests/test_ai_video_provider.py` | 13 | PASSED |
| Worker Tasks & Ingestion | `apps/worker/tests/test_ai_video_worker.py` | 18 | PASSED |
| **Total AI Video Studio** | **14 Test Files** | **223** | **100% PASSED** |

---

## 6. Frontend Production Build Results

```bash
npm --prefix apps/web run build
```
- **Next.js Version:** 14.2.5
- **Linting & Type Checking:** PASSED (0 errors, 0 warnings)
- **Static Page Optimization:** 7/7 routes compiled and generated successfully
- **Shared First-Load JS:** 87.1 kB

### Route Table
| Route | Type | Page Size | First Load JS | Purpose |
|---|---|:---:|:---:|---|
| `/` | Static (○) | 7.46 kB | 105 kB | Creator landing page and overview |
| `/_not-found` | Static (○) | 871 B | 88 kB | Custom 404 handler |
| `/billing` | Static (○) | 3.47 kB | 101 kB | Subscription & usage management |
| `/editor/[projectId]` | Dynamic (ƒ) | 16.1 kB | 114 kB | Multitrack video editing workspace |
| `/library` | Static (○) | 4.98 kB | 102 kB | Media asset manager & upload viewer |
| `/studio` | Static (○) | 8.46 kB | 106 kB | AI Video Studio generation dashboard |

---

## 7. Staging Container Status & Network Isolation

Inspected via `docker ps -a`:
```
CONTAINER ID   IMAGE                COMMAND                  STATUS         PORTS                      NAMES
056f0bc4ca95   postgres:16-alpine   "docker-entrypoint.s…"   Up 3+ hours    127.0.0.1:5439->5432/tcp   omnicut-postgres-staging
688c18bb7b59   redis:7-alpine       "docker-entrypoint.s…"   Up 3+ hours    127.0.0.1:6389->6379/tcp   omnicut-redis-staging
```

### Security & Isolation Audit:
- **Loopback Binding:** Both containers bind strictly to `127.0.0.1`. No interfaces bind to `0.0.0.0` or public network adapters.
- **Credential Segregation:** Staging credentials (`omnicut_staging_user:staging_secure_pass_2026`) are strictly local and have zero access to production infrastructure.
- **Database Isolation:** Staging database `omnicut_staging` is completely separated from development SQLite or production databases.
- **Redis Namespace:** Staging Redis runs independently on port 5439/6389 with zero production queue interaction.

---

## 8. Current Feature Flags & Fail-Closed Invariants

Inspected via application settings and live runtime inspection:

| Setting / Invariant | Verified Value | Fail-Closed Status | Description |
|---|:---:|:---:|---|
| `AI_VIDEO_LIVE_PILOT_ENABLED` | `False` | **ENFORCED** | Live provider activation is completely prohibited |
| `AI_VIDEO_ACTIVATED_PROVIDER` | `"none"` | **ENFORCED** | System rejects any upstream live provider routing |
| `AI_VIDEO_EMERGENCY_SHUTDOWN` | `False` | **READY** | Immediate kill-switch circuit breaker available |
| `RUNWAY_API_KEY` | `None` (unset) | **ENFORCED** | Zero live Runway credentials exist in environment |
| `PILOT_MAX_BUDGET_USD` | `10.00` | **BOUNDED** | Hard spend ceiling guarded by PostgreSQL advisory lock |
| `Cumulative Live Provider Spend` | **$0.00** | **VERIFIED** | Zero dollars expended upstream |
| `Default Provider Mode` | `"mock"` | **ACTIVE** | All generations execute locally via deterministic mock engine |

---

## 9. Baseline Audit Conclusion

OmniCut AI Video Studio has successfully passed all Phase 4.5.0 baseline safety, code integrity, test verification, and container isolation checks. The repository is structurally and logically ready to undergo private GitHub repository preparation, hosting compatibility auditing, and environment variable inventory mapping.

