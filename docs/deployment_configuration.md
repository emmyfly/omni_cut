# OmniCut Deployment Configuration Guide

This document provides a comprehensive specification of every environment variable used across the OmniCut platform, including its scope, consumer services, defaults, and security best practices.

---

## 1. Environment Profiles Matrix

OmniCut supports four distinct environment profiles:

| Environment | Use Case | Database | Storage | Auth Required | Celery | Logging |
|---|---|---|---|:---:|:---:|:---:|
| **`development`** | Local developer iteration | SQLite fallback | Local disk | No (dev user) | Optional | DEBUG (standard) |
| **`test`** | Automated Pytest suites | In-memory SQLite | Temp dir | No | Disabled | WARNING (standard) |
| **`staging`** | Integration & pre-release | PostgreSQL | S3/MinIO bucket | Yes | Enabled | INFO (JSON) |
| **`production`** | Live creator traffic | PostgreSQL (pooled) | S3 (Cloudflare R2/AWS) | Yes | Enabled | INFO (JSON) |

---

## 2. Environment Variables Directory

### 2.1 Core Application & Security Settings

| Variable Name | Purpose | Scope | Service | Default | Production Requirement |
|---|---|:---:|:---:|:---:|:---:|
| `ENVIRONMENT` | Target environment mode | Private | All | `development` | Must be `production` |
| `DEBUG` | Enables verbose error traces | Private | API | `false` | Must be `false` |
| `REQUIRE_AUTH` | Mandates valid JWT on all requests | Private | API | `false` (dev) | **Must be `true`** |
| `SECRET_KEY` | Cryptographic signature for HS256 JWTs | Private | API | dev default | **Must be $\ge$ 32 char random hex string** |
| `ALGORITHM` | JWT signing algorithm | Private | API | `HS256` | `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES`| Duration before JWT expiration | Private | API | `10080` (7 days) | `1440` (24 hours) recommended |
| `RATE_LIMIT_ENABLED` | Token-bucket rate limiting enforcement | Private | API | `true` | Must be `true` |

> [!WARNING]
> In `production`, OmniCut will immediately abort startup if `SECRET_KEY` is shorter than 32 characters or uses known default values (`dev-super-secret-key...`, `secret`, `changeme`, etc.).

---

### 2.2 Database & Connection Pooling

| Variable Name | Purpose | Scope | Service | Default | Production Requirement |
|---|---|:---:|:---:|:---:|:---:|
| `DATABASE_URL` | Async SQLAlchemy PostgreSQL connection URI | Private | API, Worker | `sqlite+aiosqlite:///./omnicut_dev.db` | **PostgreSQL URL required** (`postgresql+asyncpg://...`) |
| `DB_POOL_SIZE` | Persistent connection pool size | Private | API | `10` | `20` recommended |
| `DB_MAX_OVERFLOW` | Maximum burst connections over pool size | Private | API | `20` | `30` recommended |
| `DB_POOL_TIMEOUT` | Seconds to wait for available connection | Private | API | `30` | `30` |
| `DB_POOL_RECYCLE` | Recycle connection age in seconds | Private | API | `1800` | `1800` |
| `DB_POOL_PRE_PING`| Connection liveness ping before query | Private | API | `true` | Must be `true` |

---

### 2.3 Redis & Worker Queue Configuration

| Variable Name | Purpose | Scope | Service | Default | Production Requirement |
|---|---|:---:|:---:|:---:|:---:|
| `REDIS_URL` | Redis URI for task broker and caching | Private | API, Worker | `redis://localhost:6379/0` | Authenticated Redis URI required |
| `REDIS_MAX_CONNECTIONS` | Redis client connection ceiling | Private | API | `50` | `100` |
| `REDIS_SOCKET_TIMEOUT` | Redis socket connection timeout (seconds) | Private | API | `5.0` | `5.0` |
| `ENABLE_CELERY` | Offload renders/ingests to background workers | Private | API | `false` | Must be `true` |
| `WORKER_CONCURRENCY` | Maximum concurrent task executions per worker | Private | Worker | `2` | 2–4 per worker node (based on CPU) |
| `WORKER_PREFETCH_MULTIPLIER`| Celery tasks prefetched per process | Private | Worker | `1` | `1` (prevents task hoarding) |
| `QUEUE_INGEST` | Queue name for media probing and proxies | Private | API, Worker | `ingest` | `ingest` |
| `QUEUE_RENDER` | Queue name for FFmpeg video renders | Private | API, Worker | `render` | `render` |
| `QUEUE_ANALYZE` | Queue name for AI transcriptions and scene cuts | Private | API, Worker | `analyze` | `analyze` |
| `TASK_TIME_LIMIT` | Hard task execution limit in seconds (SIGKILL) | Private | Worker | `1800` (30 min) | `1800` |
| `TASK_SOFT_TIME_LIMIT` | Soft task limit for graceful termination | Private | Worker | `1500` (25 min) | `1500` |
| `TASK_MAX_RETRIES` | Max attempts for transient worker failures | Private | Worker | `3` | `3` |
| `TASK_RETRY_DELAY` | Initial exponential backoff delay (seconds) | Private | Worker | `5.0` | `5.0` |

---

### 2.4 Cloud Object Storage (S3-Compatible)

| Variable Name | Purpose | Scope | Service | Default | Production Requirement |
|---|---|:---:|:---:|:---:|:---:|
| `USE_LOCAL_STORAGE_FALLBACK` | Save files to local disk instead of S3 | Private | API, Worker | `true` (dev) | **Must be `false` in production** |
| `S3_ENDPOINT_URL` | S3 API endpoint URL (AWS, Cloudflare R2, MinIO) | Private | API, Worker | `http://localhost:9000` | S3 HTTPS endpoint |
| `S3_ACCESS_KEY` | Storage IAM / Access Key ID | Private | API, Worker | `minioadmin` | Valid IAM access key |
| `S3_SECRET_KEY` | Storage IAM / Secret Key | Private | API, Worker | `minioadmin` | Valid IAM secret key |
| `S3_BUCKET_NAME` | S3 bucket containing raw and rendered assets | Private | API, Worker | `omnicut-media` | Unique production bucket name |
| `S3_REGION` | S3 AWS/R2 region identifier | Private | API, Worker | `us-east-1` | e.g. `af-south-1` or `auto` (R2) |

---

### 2.5 AI & Multimodal LLM Providers

| Variable Name | Purpose | Scope | Service | Default | Production Requirement |
|---|---|:---:|:---:|:---:|:---:|
| `AI_PROVIDER` | Active AI provider (`gemini`, `openai`, `mock`) | Private | API | `mock` | `gemini` or `openai` |
| `GEMINI_API_KEY` | Google AI Studio or Vertex AI API Key | Private | API | None | Required if `AI_PROVIDER=gemini` |
| `GEMINI_MODEL` | Google Gemini model identifier | Private | API | `gemini-1.5-pro`| `gemini-1.5-pro` |
| `OPENAI_API_KEY` | OpenAI API Key | Private | API | None | Required if `AI_PROVIDER=openai` |
| `OPENAI_MODEL` | OpenAI GPT model identifier | Private | API | `gpt-4o` | `gpt-4o` |
| `AI_REQUEST_TIMEOUT_SECONDS` | Timeout for AI prompt execution | Private | API | `120` | `120` |

---

### 2.6 Regional African Payment Gateways

| Variable Name | Purpose | Scope | Service | Default | Production Requirement |
|---|---|:---:|:---:|:---:|:---:|
| `PAYSTACK_SECRET_KEY` | Paystack secret key | Private | API | None | Live key (`sk_live_...`) |
| `PAYSTACK_PUBLIC_KEY` | Paystack public key | Private | API | None | Live key (`pk_live_...`) |
| `FLUTTERWAVE_SECRET_KEY` | Flutterwave secret key | Private | API | None | Live key (`FLWSECK-...`) |
| `FLUTTERWAVE_PUBLIC_KEY` | Flutterwave public key | Private | API | None | Live key (`FLWPUBK-...`) |
| `PAYMENT_WEBHOOK_SECRET` | Cryptographic secret for webhook HMAC verification | Private | API | dev default | **Must be 32+ character random secret** |

---

### 2.7 Frontend Client-Side & Routing

| Variable Name | Purpose | Scope | Service | Default | Production Requirement |
|---|---|:---:|:---:|:---:|:---:|
| `NEXT_PUBLIC_API_URL` | Public API endpoint called by browser | **Public** | Web | `http://localhost:8000/api/v1` | `https://api.omnicut.africa/api/v1` |
| `INTERNAL_API_URL` | Private network address for Next.js SSR / rewrites | Private | Web | None | `http://api:8000` (Docker) |
| `FRONTEND_URL` | Allowed origin for payment callbacks | Private | API | `http://localhost:3000` | `https://app.omnicut.africa` |
| `CORS_ORIGINS` | Comma-separated list of allowed CORS domains | Private | API | localhost list | Strict domain whitelist (no wildcards) |

---

## 3. Cryptographic Secret Generation

To generate secure secrets for `SECRET_KEY` and `PAYMENT_WEBHOOK_SECRET`, run:

```bash
# Generate 64-character hex cryptographic secret
python3 -c "import secrets; print(secrets.token_hex(32))"
```

## 4. Verification & Health Monitoring

Verify configuration compliance before any release:

```bash
# Execute deployment pre-flight verification
bash scripts/deploy_check.sh
```

