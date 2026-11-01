# OmniCut Infrastructure & Resource Planning Specification

This specification documents the infrastructure topology, PostgreSQL migrations, Redis queue architecture, S3 storage integration, and resource sizing for the OmniCut AI Video Editing Platform.

---

## 1. System Topology Architecture

```
                 Internet / CDN (Cloudflare)
                             │
            ┌────────────────┴────────────────┐
            ▼                                 ▼
   [Next.js 14 Frontend]            [FastAPI REST API]
   (Port 3000 / SSR & Canvas)        (Port 8000 / HS256 JWT)
                                              │
                        ┌─────────────────────┼─────────────────────┐
                        ▼                     ▼                     ▼
             [PostgreSQL 16 Cluster]   [Redis 7 Broker]    [S3 / Cloudflare R2]
             (Connection Pooled: 20)   (AOF Persistence)   (Presigned URL Uploads)
                                              │
                                              ▼
                                    [Celery Render Workers]
                                    (FFmpeg 6 / Hardware-accel)
```

---

## 2. Component Specifications

### 2.1 PostgreSQL (Database Tier)
- **Engine Version:** PostgreSQL 16 Alpine.
- **Migration Engine:** Alembic (asyncpg driver) via `alembic.ini` and `migrations/versions/`.
- **Schema & Indexes:**
  - `users`: Indexed on `email` (unique).
  - `projects`: Indexed on `user_id`, foreign key to `users.id` (ON DELETE CASCADE).
  - `timelines`: Indexed on `project_id`. Versioned snapshots prevent timeline collision.
  - `assets`: Indexed on `status`, `user_id`, `project_id`.
  - `jobs`: Indexed on `status`, `project_id`, `task_type`.
  - `exports`: Indexed on `project_id`, `timeline_id`, `status`.
  - `payment_transactions`: Indexed on `reference` (unique), `status`, `user_id`.
  - `video_templates`: Indexed on `category`, `is_system`, `user_id`.
  - `brand_profiles`: Indexed on `user_id`.
  - `usage_records`: Indexed on `user_id`, `event_type`.
- **Connection Pooling:**
  - `DB_POOL_SIZE`: 20 connections.
  - `DB_MAX_OVERFLOW`: 30 burst connections.
  - `DB_POOL_TIMEOUT`: 30 seconds.
  - `DB_POOL_RECYCLE`: 1800 seconds (prevents stale NAT/firewall drops).
  - `DB_POOL_PRE_PING`: True (verifies connection liveness before checkout).
- **Transaction Handling:**
  - Scoped async sessions with atomic `async with AsyncSessionLocal() as session:` context managers. Automatic rollback on unhandled exceptions.
- **Disaster Recovery & Backup:**
  - Automated backups via `python3 scripts/backup_manager.py backup` (compressed `.sql.gz` with SHA-256 integrity verification).

---

### 2.2 Redis 7 (Message Broker & Cache)
- **Role:** Celery task queue broker, Celery result backend, sliding-window rate limiting.
- **Queue Persistence:** Redis configured with Append-Only File (`--appendonly yes`) guaranteeing task persistence across daemon restarts.
- **Eviction Policy:** `maxmemory-policy noeviction`. Queue tasks must never be evicted automatically by LRU keys.
- **Network Security:** Must never be exposed to public interfaces. Binds strictly to container network `services.redis` or private VPC.
- **Connection Resilience:**
  - `REDIS_SOCKET_TIMEOUT`: 5.0 seconds.
  - `REDIS_RETRY_ON_TIMEOUT`: True.
  - `broker_transport_options`: `visibility_timeout: 3600` (1 hour task visibility before requeue), `max_retries: 5`.
  - `result_expires`: 86400 (results automatically expire after 24 hours).

---

### 2.3 Celery Rendering & Ingestion Workers
- **Worker Concurrency:** Default 2–4 processes per worker node.
- **Task Queues:**
  - `ingest`: Media probing, format validation, and proxy generation.
  - `render`: FFmpeg filtergraph multi-clip video synthesis and transitions.
  - `analyze`: Speech transcription, speaker diarization, scene detection.
- **Resource Protection & Memory Ceiling:**
  - `worker_max_tasks_per_child`: 50 (prevents memory fragmentation).
  - `worker_max_memory_per_child`: 1,048,576 KB (1 GB per worker process).
  - `task_soft_time_limit`: 1,500s (25 minutes).
  - `task_time_limit`: 1,800s (30 minutes).
- **Graceful Shutdown:** Workers respond to `SIGTERM` / `SIGINT` by waiting up to 60 seconds for in-flight tasks to complete before termination.

---

### 2.4 Cloud Media Storage (S3-Compatible)
- **Supported Backends:** AWS S3, Cloudflare R2, MinIO.
- **Object Access:** Strict private bucket access. No public read ACLs.
- **Presigned URLs:** Time-limited presigned URLs (PUT for upload, GET for download) with 3600s TTL.
- **Multipart Uploads:** Boto3 `TransferConfig` automatically chunks uploads $>8$ MB into concurrent multipart streams.
- **Immutability & Overwrite Protection:** Every asset upload generates a unique UUID-based storage key (`projects/{project_id}/raw/{uuid}_{filename}`). Original media cannot be overwritten.
- **Local-to-S3 Migration:** Automated via `python3 scripts/migrate_storage_to_s3.py [--dry-run]`.

---

## 3. Resource Requirements & Capacity Planning

Below are the minimum and recommended hardware specifications, distinguishing empirically measured values from deployment estimates:

| Component | Minimum Specs | Recommended Production | Measured Baseline | Sizing Basis |
|---|---|---|---|---|
| **API Service** | 1 vCPU, 512 MB RAM | 2 vCPU, 2 GB RAM | ~75 MB idle, ~140 MB load | Measured in test harness |
| **Frontend (Next.js)** | 1 vCPU, 512 MB RAM | 2 vCPU, 2 GB RAM | ~85 MB idle, 87.1 kB bundle | Next.js 14 production build |
| **PostgreSQL 16** | 1 vCPU, 1 GB RAM | 2–4 vCPU, 4–8 GB RAM | ~60 MB idle, 11 indexed tables | Estimated based on 50 conn pool |
| **Redis 7** | 0.5 vCPU, 256 MB RAM | 1 vCPU, 1 GB RAM | ~15 MB idle, ~45 MB under load | Measured with Celery tasks |
| **Worker (Per Node)** | 2 vCPU, 2 GB RAM | 4 vCPU, 8 GB RAM | ~168 MB/render, 100–180% CPU | Measured during FFmpeg rendering |
| **Temp Storage** | 20 GB SSD | 100–250 GB NVMe SSD | ~3x raw clip size during render | Scratch disk for chunks & renders |

> [!TIP]
> **Worker Scaling Rule:** For high-throughput production, scale worker nodes horizontally based on queue depth (`celery -A apps.worker.src.celery_app.celery_app inspect reserved`). Each worker process should be allocated at least 1 dedicated CPU core and 2 GB RAM.

