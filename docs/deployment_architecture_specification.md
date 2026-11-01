# OmniCut Deployment Architecture & Infrastructure Strategy

**Platform:** OmniCut AI Video Editing Platform  
**Phase:** 15.4 (Deployment Architecture & Topology Validation)  
**Status:** Validated Specification (No Paid Resources Purchased)  
**Date:** November 1, 2026  

---

## 1. Architecture Audit

A comprehensive audit of the production codebase establishes the following service requirements:

| Component | Technology | Runtime Requirements | Network Boundaries | Storage & State |
|---|---|---|---|---|
| **Frontend** | Next.js 14.2 (React 18, Tailwind, Zustand) | Node.js 18.17+ / Edge runtime | Inbound HTTPS (:443) from public internet | Stateless UI; calls REST API and streams S3 proxies |
| **Backend API** | FastAPI 0.115, Uvicorn, Python 3.12 | Multi-worker Python container (`docker/Dockerfile.api`) | Inbound HTTPS (:443); Outbound to DB (:5432), Redis (:6379), S3 (:443), AI (:443) | Stateless REST service; pooled PostgreSQL & Redis |
| **Database** | PostgreSQL 16 Alpine | Managed relational cluster with asyncpg driver | Inbound TCP (:5432) isolated to private VPC/network | 11 relational tables; Alembic async migrations |
| **Message Broker** | Redis 7.0+ | In-memory key-value store with AOF persistence | Inbound TCP (:6379) isolated to private VPC/network | Celery broker, result backend (24h TTL), rate limits |
| **Render Workers** | Celery 5.4, Python 3.12, FFmpeg 6.1 | Dedicated compute container (`docker/Dockerfile.worker`) | Outbound to Redis (:6379), DB (:5432), S3 (:443) | Stateful during transcode; NVMe scratch disk |
| **Media Storage** | S3-Compatible (Cloudflare R2 / AWS S3) | HTTP REST API with SigV4 authentication | Inbound HTTPS (:443) for presigned PUT/GET | Immutable raw media, proxies, waveforms, MP4 exports |

---

## 2. Provider Compatibility Matrix

| Provider | Service Role | Compatibility | Key Advantages | Critical Limitations & Mitigations |
|---|---|:---:|---|---|
| **Vercel** | Frontend Hosting | **Exceptional** | Native Next.js 14 optimization, global edge CDN, automatic preview branches, instant rollbacks | Serverless timeout is 10s (Hobby) or 60s (Pro). *Mitigation:* Next.js only serves UI; renders run on background workers. |
| **Render** | API & Worker PaaS | **High** | Git-push Docker deploys, native Dockerfile support, zero-downtime rolling deploys, unified `render.yaml` | Shared vCPU instances may throttle sustained FFmpeg encoding. *Mitigation:* Provision dedicated CPU worker plan or scale horizontally. |
| **Hetzner Cloud** | Dedicated Rendering VPS | **Superior** | Best compute-to-cost ratio in industry (€14/mo for 4 vCPU, 8 GB RAM, NVMe). Unthrottled encoding throughput | Self-managed host configuration. *Mitigation:* Managed via Docker Compose or simple container runners. |
| **Cloudflare R2** | Object Storage | **Exceptional** | **$0.00 data egress fees**, full S3 API compatibility (boto3), global distribution | Class A ($4.50/M) and Class B ($0.36/M) request pricing. *Mitigation:* Boto3 batching and aggressive browser caching. |
| **AWS S3** | Object Storage | **Standard** | Industry standard durability (99.999999999%), global availability zones | High egress costs ($0.09/GB). 15 TB egress = $1,350/mo. *Mitigation:* Use Cloudflare R2 as primary. |
| **Neon / Supabase** | Managed PostgreSQL | **High** | Instant branching, serverless auto-pause, PgBouncer built-in | Cold-start latency if paused. *Mitigation:* Use standard Render Postgres or always-on Neon plan. |
| **Render Redis** | Managed Redis | **High** | Internal VPC networking, automated AOF persistence, zero public exposure | Memory ceiling limits. *Mitigation:* Set `maxmemory-policy noeviction` and 24h Celery result TTL. |

---

## 3. Deployment Topology

### 3.1 Architecture Diagram

```
                        [End Users / Creators]
                                  │
                  ┌───────────────┴───────────────┐
                  │ (HTTPS: 443)                  │ (Direct Presigned PUT/GET)
                  ▼                               ▼
       [Vercel Global Edge CDN]       [Cloudflare R2 Storage]
      (app.omnicut.africa / Next.js)  (media.omnicut.africa)
                  │                               ▲
                  │ REST API Calls                │ Proxies / Renders
                  ▼                               │
      [Render Ingress / Load Balancer]            │
        (api.omnicut.africa:443)                  │
                  │                               │
         ┌────────┴────────┐                      │
         ▼                 ▼                      │
   [API Replica 1]   [API Replica 2]              │
   (FastAPI / HS256) (FastAPI / HS256)            │
         │                 │                      │
         ├─────────────────┼──────────────┐       │
         ▼                 ▼              ▼       │
   [PostgreSQL 16]     [Redis 7]    [External AI] │
   (Managed DB:5432)  (Broker:6379) (Gemini/GPT4) │
                           │                      │
                  ┌────────┴────────┐             │
                  ▼                 ▼             │
          [Render Worker 1] [Render Worker 2]─────┘
          (FFmpeg Filter)   (FFmpeg Filter)
```

### 3.2 Network Communication & Authentication Boundaries

1. **Client-to-Frontend:** Encrypted TLS 1.3 HTTPS. No backend secrets exposed.
2. **Client-to-API:** Bearer JWT in `Authorization` header. Strict rate limiting (30 auth req/min, 20 expensive req/min).
3. **Client-to-Storage:** Direct binary upload via time-limited (3600s) presigned S3 PUT URL. Video proxies streamed via presigned GET URL. Bypasses API servers for raw video ingestion, keeping API latency and RAM negligible.
4. **API-to-Datastores:** Strict internal private network. PostgreSQL requires database user credentials and TLS connection. Redis requires `requirepass` authentication.
5. **Worker-to-Infrastructure:** Workers authenticate to Redis to pop tasks (`BLPOP`), connect to PostgreSQL to report progress, download raw footage from S3 via SigV4, render locally on NVMe scratch disk, and upload final MP4 directly to S3.
6. **Failure Dependencies:**
   - If Redis is down: API queues reject new jobs (503); existing DB and web traffic unaffected.
   - If AI provider is down: API falls back gracefully; timeline and standard FFmpeg rendering remain fully operational.
   - If S3 is down: Uploads fail fast; cached timeline metadata in PostgreSQL remains protected.

---

## 4. Cost Estimation Across Growth Tiers

> [!NOTE]
> All figures below are monthly operational estimates based on current published provider pricing (Vercel Pro $20, Render standard instances, Cloudflare R2 $0.015/GB with zero egress, Google Gemini API pricing). Exact costs will fluctuate with exchange rates and actual creator engagement.

### 4.1 Tier Comparison Summary

| Service Component | Tier 1: Early Testing (10 Creators) | Tier 2: Small Beta (100 Creators) | Tier 3: Early Growth (1,000 Creators) |
|---|:---:|:---:|:---:|
| **Frontend (Vercel)** | $0.00 (Hobby) | $20.00 (Pro) | $20.00 (Pro) |
| **API Backend (Render)** | $7.00 (Starter) | $25.00 (Standard) | $50.00 (2x Standard HA) |
| **Rendering Compute (Workers)** | $15.00 (1x Worker) | $50.00 (2x Workers) | $170.00 (Render or Hetzner Cluster) |
| **PostgreSQL Database** | $7.00 (Starter) | $20.00 (Standard) | $50.00 (Pro DB with 50+ conn) |
| **Redis Broker** | $0.00 (Free / Starter) | $10.00 (Standard) | $20.00 (Pro Redis AOF) |
| **Object Storage (R2)** | $0.75 (50 GB) | $7.50 (500 GB) | $90.00 (6 TB) |
| **Data Egress Bandwidth** | **$0.00** (Cloudflare R2) | **$0.00** (Cloudflare R2) | **$0.00** (Cloudflare R2) |
| **AI Provider (Gemini Flash/Pro)** | $3.50 (200 requests) | $28.00 (3,200 requests) | $160.00 (40,000 requests) |
| **Estimated Total Monthly Cost** | **~$33.25 / month** | **~$160.50 / month** | **~$560.00 / month** |

### 4.2 Key Cost Driver Highlights
1. **Zero-Egress Storage Advantage:** If hosted on AWS S3, Tier 3 data transfer (15 TB) would cost **$1,350.00/month** in bandwidth alone. Cloudflare R2 eliminates this cost entirely ($0 egress).
2. **AI Provider Tiering:** Leveraging Gemini 1.5 Flash for common text edits and Pidgin translation ($0.075/1M tokens) while reserving Gemini 1.5 Pro for multimodal visual analysis keeps AI costs under $0.004 per generated video.
3. **Cost per Active Creator:**
   - Tier 1: ~$3.32 / creator / month
   - Tier 2: ~$1.60 / creator / month
   - Tier 3: ~$0.56 / creator / month
   *(Platform subscription at $10–$25/month yields 80–95% gross margin!)*

---

## 5. Resource Planning & Sizing Requirements

Using empirical data from Phase 13 performance profiling:

| Parameter | Recommended Specification | Empirical Baseline / Justification |
|---|---|---|
| **Worker CPU Allocation** | 2 dedicated vCPUs per active render slot | FFmpeg `libx264` multi-threading utilizes 100–180% CPU during 1080p encoding. |
| **Worker RAM Allocation** | 2 GB per worker concurrency slot | Measured render footprint: 168 MB (single clip), 324 MB (complex crossfade). 2 GB affords a 6x safety margin. |
| **Temporary Scratch Disk** | 100 GB NVMe per worker node | Temporary chunk assembly + dual raw clips + uncompressed filtergraph buffers require ~3x raw clip size. |
| **Worker Concurrency** | 2 concurrent renders per node | Tested in Phase 13: 2 simultaneous renders completed in 15.4s without memory degradation or packet loss. |
| **Database Connections** | Max 50 connections (`pool_size=20, max_overflow=30`) | Keeps PostgreSQL memory usage below 250 MB while easily sustaining 250 requests/sec. |
| **Queue Ceiling** | Max 500 items in Redis `render` queue | Average wait time at 26 renders/day is $<1.5$ seconds. If queue exceeds 500, trigger horizontal worker autoscaling. |
| **Storage Growth Model** | ~5 GB net storage per creator/month | Based on 500 MB raw uploads, 80 MB 360p proxies, and 150 MB final export (with 30-day proxy retention). |

---

## 6. Domain, DNS & Networking Specification

### 6.1 Domain Configuration

| Hostname | Target Service | Record Type | Value / Destination | SSL / TLS Certificate |
|---|---|:---:|---|:---:|
| `omnicut.africa` | Landing / Marketing | CNAME | `cname.vercel-dns.com` | Automated Cloudflare / Let's Encrypt |
| `app.omnicut.africa` | Next.js Web Application | CNAME | `cname.vercel-dns.com` | Automated Cloudflare / Let's Encrypt |
| `api.omnicut.africa` | FastAPI REST Backend | CNAME | `omnicut-api.onrender.com` | Automated Cloudflare / Let's Encrypt |
| `media.omnicut.africa` | Cloudflare R2 Media Bucket | CNAME | `<bucket_id>.r2.cloudflarestorage.com` | Cloudflare Universal SSL |

### 6.2 Storage CORS Configuration ([`config/storage_cors.json`](file:///home/emmanuel/Pictures/video%20editting/config/storage_cors.json))
Direct browser-to-bucket uploading requires specific S3/R2 CORS headers:
- **Allowed Origins:** `https://app.omnicut.africa`, `https://staging.omnicut.africa`
- **Allowed Methods:** `GET`, `PUT`, `HEAD`, `POST`
- **Allowed Headers:** `*`
- **Exposed Headers:** `ETag`, `Content-Length`, `Content-Type`, `x-amz-server-side-encryption`
- **Max Age:** `3600` seconds

---

## 7. Deployment Configuration Files

The following deployment manifests are validated and tracked in the repository:
1. **[`render.yaml`](file:///home/emmanuel/Pictures/video%20editting/render.yaml):** Declarative blueprint defining PostgreSQL 16, Redis 7, FastAPI backend service, and dedicated Celery render worker.
2. **[`apps/web/vercel.json`](file:///home/emmanuel/Pictures/video%20editting/apps/web/vercel.json):** Hardened Next.js security headers (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`).
3. **[`config/storage_cors.json`](file:///home/emmanuel/Pictures/video%20editting/config/storage_cors.json):** S3/R2 CORS definition for client-side resumable uploads.
4. **[`docker/Dockerfile.api`](file:///home/emmanuel/Pictures/video%20editting/docker/Dockerfile.api):** Hardened multi-stage non-root container for FastAPI.
5. **[`docker/Dockerfile.worker`](file:///home/emmanuel/Pictures/video%20editting/docker/Dockerfile.worker):** Standalone FFmpeg compute container for Celery workers.

---

## 8. Risk Analysis & Mitigation Strategies

| Risk Factor | Severity | Impact | Mitigation Strategy Implemented |
|---|:---:|---|---|
| **Egress Bandwidth Shock** | **Critical** | Massive cloud bill from streaming raw/proxy video | Standardized on Cloudflare R2 ($0 egress fees) instead of AWS S3. |
| **Worker Resource Exhaustion** | **High** | Worker OOM crash during concurrent 4K renders | Strict worker process recycling (`worker_max_tasks_per_child=50`), 1 GB memory limit per child, and `WorkerConcurrencyManager` slot semaphore. |
| **Database Connection Exhaustion** | **High** | API 500 errors under burst traffic | SQLAlchemy async connection pool with `DB_POOL_SIZE=20` and `DB_MAX_OVERFLOW=30`; PgBouncer enabled if traffic exceeds 10k users. |
| **Long-Running Render Timeouts** | **Medium** | HTTP gateways aborting render requests | Renders offloaded strictly to Celery workers via Redis; client polls progress asynchronously (`/jobs/{id}`). No long-running HTTP connections. |
| **Regional Latency (African Market)** | **Medium** | High latency on uploads for Nigerian/Kenyan creators | Chunked resumable upload endpoints (`/upload-chunk`), 360p lightweight proxy generation, and edge DNS routing via Cloudflare. |
| **Provider Lock-In** | **Low** | Trapped on proprietary platform | Zero vendor lock-in. 100% of services run in standard Docker containers (`Dockerfile.api`, `Dockerfile.worker`) and open standards (PostgreSQL, Redis, S3). |

---

## 9. Exact Deployment Prerequisites Checklist

Before executing Phase 16 (live deployment):
- [ ] **DNS & Domain:** Acquire domain (`omnicut.africa`) and configure Cloudflare DNS zone.
- [ ] **Object Storage:** Create Cloudflare R2 bucket (`omnicut-production-media`) and apply [`config/storage_cors.json`](file:///home/emmanuel/Pictures/video%20editting/config/storage_cors.json).
- [ ] **Secrets Generation:** Generate cryptographically secure `SECRET_KEY` and `PAYMENT_WEBHOOK_SECRET` via `python3 -c "import secrets; print(secrets.token_hex(32))"`.
- [ ] **AI API Keys:** Provision production API keys in Google AI Studio (Gemini) and/or OpenAI.
- [ ] **Payment Gateways:** Retrieve live secret/public keys and webhook URLs from Paystack and Flutterwave dashboards.
- [ ] **Pre-Flight Pass:** Run `bash scripts/deploy_check.sh` on the staging host to confirm 6/6 system binary, database, and storage checks.

