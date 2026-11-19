# OmniCut AI Video Studio
## AI-V6 Phase 4.3.1 — Live Pilot Environment Preparation Report

**Report Identifier:** `OMNICUT-AIV6-P4.3.1-PREP-001`  
**Execution Mode:** READ-ONLY Technical Review & Pre-Flight Architecture Planning  
**Date:** November 3, 2026  
**Auditor / Reviewer:** Antigravity AI Engineering & Security Agent  
**Target Environment:** Isolated Sandbox Environment  
**Active Live Pilot Status:** `AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`  

---

## 1. Executive Summary & Objective

In preparation for a future, tightly controlled single-provider live sandbox pilot using the **Runway API (`runway:gen4_turbo`)**, this report establishes a comprehensive technical assessment and actionable pre-flight checklist. 

All 10 required architectural domains have been audited in **READ-ONLY** mode against the actual codebase. This audit confirms that while the orchestration, financial tracking, SSRF protections, and emergency controls are architecturally sound, **two critical pre-flight code wiring items and two administrative actions must be completed before the first paid generation is executed**.

```
┌──────────────────────────────────────────────────────────────────────────┐
│                     ENVIRONMENT PREPARATION VERDICT                     │
│                                                                          │
│               STATUS: PREPARATION COMPLETE — GAPS IDENTIFIED             │
│                                                                          │
│  The repository architecture is 90% ready for the live pilot.            │
│  CRITICAL DISCOVERY: Secret injection wiring in `video_gen.py` and the   │
│  `RunwayAIVideoProvider` constructor must be updated to pass             │
│  `settings.RUNWAY_API_KEY` before live traffic can authenticate.         │
│                                                                          │
│  NO LIVE API CALLS, PURCHASES, OR CONFIG CHANGES HAVE BEEN MADE.         │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Readiness Status Matrix (10 Core Inspection Domains)

| Domain | Inspected Code / Component | Status | Readiness Assessment & Findings |
| :--- | :--- | :--- | :--- |
| **1. Provider Adapter & Model IDs** | `apps/api/src/ai/providers/runway_video_provider.py`<br>`apps/api/src/ai/capability_registry.py` | **READY** | Implements official `2024-11-06` API spec. Targets active `gen4_turbo` ($0.05/sec). Mappings for ratios and durations (5.0s, 10.0s) verified. |
| **2. API Endpoint & Authentication** | `apps/api/src/api/v1/ai_video.py`<br>`apps/api/src/core/security.py` | **READY** | Authenticated via JWT bearer tokens (`get_current_user`). Enforces single-provider activation and fail-closed pilot checks. |
| **3. Timeout & Ambiguous Submissions** | `apps/worker/src/tasks/video_gen.py:420–450` | **READY** | Upstream timeout moves job to `UNKNOWN_SUBMISSION` with `circuit_broken=True`. User quota reservation retained. Prevents repeat provider charges. |
| **4. Quota Reservation & Settlement** | `apps/api/src/services/ai_video_service.py`<br>`apps/worker/src/tasks/video_gen.py:860–890` | **READY** | Reserves duration atomically at job creation; releases and converts to `used_seconds` on completion. Idempotency key prevents double reservations. |
| **5. Emergency Shutdown Behavior** | `apps/api/src/core/config.py`<br>`apps/worker/src/tasks/video_gen.py:190–258` | **READY** | Setting `AI_VIDEO_EMERGENCY_SHUTDOWN=true` returns HTTP 503 at API; workers cancel queued jobs, attempt provider cancel handshakes, or finalize downloads. |
| **6. Secret Injection Mechanism** | `apps/api/src/core/config.py:148`<br>`apps/worker/src/tasks/video_gen.py:69`<br>`apps/api/src/ai/providers/runway_video_provider.py:43` | **ACTION REQUIRED (GAP)** | `RUNWAY_API_KEY` is defined in `Settings`, but `get_video_provider("runway")` instantiates `RunwayAIVideoProvider()` without passing `api_key=settings.RUNWAY_API_KEY`. |
| **7. Logging & Secret Redaction** | `apps/api/src/core/logging_sanitizer.py`<br>`apps/worker/src/celery_app.py` | **READY** | `SecretRedactingFilter` and `SanitizedJsonFormatter` scrub `rws_<token>`, `Bearer <token>`, API keys, and auth headers from logs and tracebacks. |
| **8. Pilot Budget Enforcement** | `apps/api/src/core/config.py:147`<br>`apps/api/src/services/ai_video_service.py:277` | **ACTION REQUIRED (GAP)** | `PILOT_MAX_BUDGET_USD` ($10.00) is defined, but total cumulative pilot spend validation across all prior jobs needs an explicit database sum query. |
| **9. Media Ingestion & FFmpeg Validation** | `apps/worker/src/media/ingestion.py`<br>`apps/worker/src/media/ffmpeg_render_engine.py` | **READY** | Ingests from whitelisted domains (`runwayml.com`, S3). Validates `ftyp` container bytes. Streams via `/usr/bin/ffmpeg` and `/usr/bin/ffprobe`. |
| **10. Worker Concurrency & Recovery** | `apps/worker/src/tasks/video_gen.py:263–349` | **READY** | Atomic submission lease (`SUBMITTING` with 300s expiration). Automatic crash recovery transitions expired leases to `UNKNOWN_SUBMISSION`. |

---

## 3. Detailed Inspection of the 10 Architectural Domains

### 3.1 Runway Provider Adapter & Model Identifiers
- **Source Files:** [`apps/api/src/ai/providers/runway_video_provider.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py), [`apps/api/src/ai/capability_registry.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py)
- **Official API Alignment:** Targets `https://api.dev.runwayml.com` using version header `X-Runway-Version: 2024-11-06`.
- **Endpoints Used:**
  - `POST /v1/text_to_video`: Asynchronous submission of text prompt, returns task ID.
  - `POST /v1/image_to_video`: Asynchronous animation of input image reference.
  - `GET /v1/tasks/{id}`: Polling endpoint tracking status (`PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED`, `CANCELLED`).
  - `DELETE /v1/tasks/{id}`: Cancellation handshake endpoint.
- **Model Identifiers:**
  - `gen4_turbo`: Cost-optimized model at **$0.05/sec** ($0.25 for 5s). Verified active on Runway Dev API.
  - `gen4.5`: Flagship model at **$0.12/sec** ($0.60 for 5s).
- **Aspect Ratio Mapping:** `_map_ratio()` maps `16:9` -> `1280:720`, `9:16` -> `720:1280`, and `1:1` -> `1024:1024`.

### 3.2 API Endpoint & Authentication Implementation
- **Source Files:** [`apps/api/src/api/v1/ai_video.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/api/v1/ai_video.py), [`apps/api/src/core/security.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/core/security.py)
- **Authentication:** All generation routes require `current_user: User = Depends(get_current_user)`.
- **Pre-Dispatch Guardrails:**
  - `_check_provider_activation("runway")` verifies:
    1. If `AI_VIDEO_EMERGENCY_SHUTDOWN=true` -> returns `HTTP 503`.
    2. If `AI_VIDEO_LIVE_PILOT_ENABLED=false` and provider != `"mock"` -> returns `HTTP 503`.
    3. If `AI_VIDEO_ACTIVATED_PROVIDER != "runway"` -> returns `HTTP 400`.
- **Worker-Side Defense-in-Depth:** [`apps/worker/src/tasks/video_gen.py:300–336`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L300-L336) independently validates activation flags, ensuring directly dispatched Celery tasks fail-closed if activation is disabled.

### 3.3 Timeout & Ambiguous-Submission Handling
- **Source Files:** [`apps/worker/src/tasks/video_gen.py:420–450`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L420-L450)
- **Timeout Trap:** `VideoProviderTimeoutError` and HTTP connection timeouts during `generate_from_text` transition the job to `UNKNOWN_SUBMISSION`.
- **Financial Protection:** The user's quota reservation (`reserved_seconds`) is intentionally preserved. Automatic task retries are blocked via `circuit_broken=True`, preventing duplicate generation requests from hitting the paid Runway API.

### 3.4 Quota Reservation & Settlement
- **Source Files:** [`apps/api/src/services/ai_video_service.py:215–280`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/services/ai_video_service.py#L215-L280), [`apps/worker/src/tasks/video_gen.py:860–890`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L860-L890)
- **Atomic Reservation:** `create_generation_job()` reserves seconds based on requested duration (5.0s) against tier limits.
- **Settlement:** On `COMPLETED`, `finalize_job_billing()` decrements `reserved_seconds` and increments `used_seconds`.
- **Idempotency Deduplication:** Re-submitting with identical `idempotency_key` returns the existing job without deducting double quota.

### 3.5 Emergency Shutdown Behavior
- **Source Files:** [`apps/api/src/api/v1/ai_video.py:52–65`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/api/v1/ai_video.py#L52-L65), [`apps/worker/src/tasks/video_gen.py:190–258`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L190-L258)
- **Switch:** `AI_VIDEO_EMERGENCY_SHUTDOWN=true`.
- **Behavior:**
  - New API submissions immediately rejected with `HTTP 503`.
  - Workers abort `QUEUED` jobs and release held quota.
  - In-flight Runway jobs call `DELETE /v1/tasks/{id}`. If confirmed cancelled, quota is released; if already rendered (`REJECTED_TOO_LATE`), the video is delivered and billed.

### 3.6 Secret Injection Mechanism (CRITICAL GAP IDENTIFIED)
- **Source Files:** [`apps/api/src/core/config.py:148`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/core/config.py#L148), [`apps/worker/src/tasks/video_gen.py:64–75`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L64-L75), [`apps/api/src/ai/providers/runway_video_provider.py:36–45`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py#L36-L45)
- **Current Code:**
  ```python
  # apps/worker/src/tasks/video_gen.py:69
  if key == "runway":
      _ACTIVE_PROVIDERS[key] = RunwayAIVideoProvider()  # <-- No api_key passed!

  # apps/api/src/ai/providers/runway_video_provider.py:43
  self._api_key = api_key or "test_runway_secret_placeholder"  # <-- Defaults to placeholder!
  ```
- **Finding:** `RUNWAY_API_KEY` is loaded in `settings`, but is never passed to `RunwayAIVideoProvider`. Without updating this wiring, all live calls will submit `Authorization: Bearer test_runway_secret_placeholder` and fail with `401 Unauthorized`.
- **Required Fix:** Wire `get_video_provider()` in `video_gen.py` to instantiate `RunwayAIVideoProvider(api_key=settings.RUNWAY_API_KEY)`.

### 3.7 Logging & Secret Redaction
- **Source Files:** [`apps/api/src/core/logging_sanitizer.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/core/logging_sanitizer.py), [`apps/worker/src/celery_app.py:50–75`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/celery_app.py#L50-L75)
- **Filter Coverage:** `SecretRedactingFilter` is registered on FastAPI and Celery root loggers. Regex targets `rws_[A-Za-z0-9_-]+` and `Bearer [A-Za-z0-9._-]+`, scrubbing secrets from standard logs and exception tracebacks.

### 3.8 Pilot Budget Enforcement (MINOR GAP IDENTIFIED)
- **Source Files:** [`apps/api/src/core/config.py:147`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/core/config.py#L147), [`apps/api/src/services/ai_video_service.py:277`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/services/ai_video_service.py#L277)
- **Current State:**
  - `PILOT_MAX_BUDGET_USD = Decimal("10.00")` is configured.
  - `MAX_GENERATION_COST_USD = Decimal("5.0000")` is enforced per request.
- **Finding:** There is currently no database aggregate query in `create_generation_job()` summing total pilot expenditure (`sum(actual_cost_usd)`) across all users to block requests when the $10 ceiling is reached.
- **Mitigation:** Because the Runway account will be funded with a **prepaid balance of exactly $10.00**, upstream credit exhaustion will naturally enforce a hard stop. However, adding an explicit platform-level cumulative spend check in the database is recommended before production scaling.

### 3.9 Media Ingestion & FFmpeg Validation
- **Source Files:** [`apps/worker/src/media/ingestion.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/media/ingestion.py), [`apps/worker/src/media/ffmpeg_render_engine.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/media/ffmpeg_render_engine.py)
- **SSRF Whitelist:** `CAPABILITY_REGISTRY["runway:gen4_turbo"]` permits media downloads only from `runwayml.com` and `runway-api-prod.s3.amazonaws.com`.
- **Validation Pipeline:**
  1. `validate_media_url_safety()` blocks private/loopback/cloud-metadata targets.
  2. DNS pre-resolution blocks DNS rebinding.
  3. Streaming download verifies ISO BMFF `ftyp` (MP4) box within first 64 bytes.
  4. File size ceiling capped at 500 MB.
  5. Probed with `ffprobe` (confirms H.264 stream and duration) before database status transitions to `COMPLETED`.

### 3.10 Worker Concurrency & Recovery
- **Source Files:** [`apps/worker/src/tasks/video_gen.py:263–349`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L263-L349)
- **Lease Mechanism:** `SUBMISSION_LEASE_SECONDS = 300.0s`. Only one worker can hold the lease.
- **Crash Recovery:** If a worker crashes during submission without recording `provider_job_id`, the lease expires after 300s, and a recovery worker marks the job `UNKNOWN_SUBMISSION` with `circuit_broken=True`.
- **Recommended Live Pilot Flag:** Launch Celery worker with `--concurrency=1` to ensure strictly serialized single-thread processing during the live test.

---

## 4. Pre-Flight Technical Checklist (Action Items Before First Paid Generation)

Before setting `AI_VIDEO_LIVE_PILOT_ENABLED=true` and submitting the first paid live generation, every item on this checklist must be verified:

### Phase A: Code & Configuration Wiring Fixes
```
[ ] A1. Wire Secret Injection in Worker:
        In `apps/worker/src/tasks/video_gen.py:69`, update:
        `_ACTIVE_PROVIDERS[key] = RunwayAIVideoProvider(api_key=settings.RUNWAY_API_KEY)`
        (And ensure `RunwayAIVideoProvider.__init__` falls back to `settings.RUNWAY_API_KEY`).

[ ] A2. Add Cumulative Platform Spend Guard:
        In `apps/api/src/services/ai_video_service.py:create_generation_job`, add a DB query:
        Check `sum(estimated_provider_cost)` for non-failed pilot jobs. If total + new cost > `PILOT_MAX_BUDGET_USD` ($10.00), reject submission with HTTP 402/503.

[ ] A3. Constrain Pilot Per-Generation Spend Cap:
        Set `MAX_GENERATION_COST_USD = Decimal("1.0000")` during the pilot phase to prevent any inadvertent multi-credit submissions.
```

### Phase B: Account & Payment Provisioning (External)
```
[ ] B1. Create Runway Developer Account:
        Register at `https://dev.runwayml.com` under the official OmniCut engineering identity.

[ ] B2. Fund Prepaid Credit Wallet:
        Top up exactly $10.00 USD (1,000 credits) using an approved Nigerian corporate USD domiciliary card or fintech virtual dollar card (Geegpay / Chipper).
        Confirm that automatic billing / auto-recharge is strictly DISABLED in Runway portal settings.

[ ] B3. Generate and Secure Live API Key:
        Create an API key in Runway Developer portal.
        Store securely in the sandbox deployment environment as `RUNWAY_API_KEY=rws_live_...`.
        VERIFY that `.env.sandbox` is listed in `.gitignore` and never committed.
```

### Phase C: Staging Environment Initialization
```
[ ] C1. Spin Up Isolated Staging Containers:
        Run `docker compose -f docker-compose.sandbox.yml up -d postgres-sandbox redis-sandbox`.
        Verify database connectivity and apply Alembic migrations.

[ ] C2. Start Dedicated Single-Concurrency Celery Worker:
        Execute: `celery -A apps.worker.src.celery_app worker -l info --concurrency=1 -Q video_generation`.
        Verify in startup logs that `SecretRedactingFilter` is installed on all log handlers.

[ ] C3. Test Rate Limiter Connectivity:
        Set `RATE_LIMIT_ENABLED=true` and confirm Redis connection succeeds without fail-closed errors.
```

### Phase D: Pre-Flight Verification & Stakeholder Approval
```
[ ] D1. Run Pre-Flight Dry Run Test:
        Verify with mock provider under staging Redis/Postgres that all state transitions work.

[ ] D2. Obtain Stakeholder Approval Sign-Off:
        Product Owner and Technical Lead sign off on initiating Step 1 (Single $0.25 Verification Generation).
```

---

## 5. Live Pilot Activation Protocol (Execution Order for First Paid Call)

Once Checklist Phases A through D are 100% complete:

1. **Activate Environment Settings:**
   ```bash
   export AI_VIDEO_LIVE_PILOT_ENABLED=true
   export AI_VIDEO_ACTIVATED_PROVIDER=runway
   export AI_VIDEO_EMERGENCY_SHUTDOWN=false
   export PILOT_MAX_BUDGET_USD=10.00
   export RUNWAY_API_KEY="rws_live_..."
   ```

2. **Execute Step 1 (Single Verification Generation):**
   - User: `pilot_admin@omnicut.africa`
   - Prompt: `"Majestic African elephant walking through acacia grove at sunrise, cinematic lighting"`
   - Parameters: Duration `5.0s`, Resolution `720p`, Aspect Ratio `16:9` (Target cost: **$0.25 USD / 25 credits**).
   - Expected Output:
     - API returns HTTP 201 with job status `QUEUED`.
     - Celery worker acquires lease, logs masked attempt ID, and calls `POST https://api.dev.runwayml.com/v1/text_to_video`.
     - Worker polls `GET /v1/tasks/{id}` until `SUCCEEDED`.
     - Ingestion downloads MP4 artifact from `runwayml.com` CDN to `./data/uploads/ai_video/...`.
     - File validated via `ffprobe` (H.264 stream confirmed).
     - Job status transitions to `COMPLETED`.

3. **Post-Generation Reconciliation:**
   - Log into `dev.runwayml.com` dashboard: verify remaining balance is exactly **975 credits ($9.75 USD)**.
   - Verify OmniCut database: confirm `actual_cost_usd = 0.2500` and `status = 'COMPLETED'`.
   - Verify logs: confirm zero leakage of `RUNWAY_API_KEY` or raw bearer tokens.

---

## 6. Confirmation of Isolation & Read-Only Execution

The reviewer certifies:
- **Zero application code was modified** during this review.
- **Zero configuration settings were altered.**
- **Zero live provider calls were made.**
- **Zero credentials or secrets were requested or configured.**
- **Active sandbox settings remain fail-closed:**
  - `AI_VIDEO_LIVE_PILOT_ENABLED = false`
  - `AI_VIDEO_ACTIVATED_PROVIDER = "none"`
  - `AI_VIDEO_EMERGENCY_SHUTDOWN = false`

*Standing by for stakeholder review.*

